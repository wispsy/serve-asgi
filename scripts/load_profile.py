"""Isolated server load/soak qualification; loopback clients are a separate process."""

import argparse
import asyncio
from collections import deque
from dataclasses import asdict
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time
import tracemalloc

from serve_asgi import Config, Server

BODY = b"x" * 1024
EVENTS = [f"data: {number:04d}\n\n".encode() for number in range(8)]
BUDGETS = {"shutdown_seconds": 2.0, "p99_seconds": 5.0,
           "retained_growth_bytes": 8 * 1024**2, "bytes_per_idle_connection": 1024**2}


def hardware():
    cpu, memory = None, None
    if sys.platform == "darwin":
        try:
            cpu = subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2, stderr=subprocess.DEVNULL).strip()
            memory = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], text=True, timeout=2, stderr=subprocess.DEVNULL))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    elif sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.split(":", 1)[0].strip() in ("model name", "Hardware"):
                    cpu = line.split(":", 1)[1].strip()
                    break
            memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError):
            pass
    return {"cpu_model": cpu, "logical_cpus": os.cpu_count(), "memory_bytes": memory}


class GateFailure(AssertionError):
    """A fixed fixture gate name, safe to retain in failure receipts."""


def require(value, label):
    if not value:
        raise GateFailure(label)


def latency(values):
    values = sorted(values)
    require(bool(values), "no completed operations")
    return {f"p{percent}_seconds": values[min(len(values) - 1, math.ceil(len(values) * percent / 100) - 1)]
            for percent in (50, 95, 99)} | {"max_seconds": values[-1], "samples": len(values)}


def snapshot(server):
    gc.collect()
    descriptors = None
    for path in ("/proc/self/fd", "/dev/fd"):
        try:
            descriptors = len(os.listdir(path))
            break
        except OSError:
            pass
    current, peak = tracemalloc.get_traced_memory()
    return {"seconds": time.monotonic(), "traced_bytes": current, "traced_peak_bytes": peak,
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
            "tasks": len(asyncio.all_tasks()), "descriptors": descriptors,
            "server": asdict(server.status)}


async def app(scope, receive, send):
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.accept"})
        while True:
            event = await receive()
            if event["type"] == "websocket.disconnect":
                return
            await send({"type": "websocket.send", "bytes": event["bytes"]})
    else:
        while (await receive()).get("more_body", False):
            pass
        path = scope["path"]
        if path == "/http":
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-length", str(len(BODY)).encode())]})
            await send({"type": "http.response.body", "body": BODY})
        else:
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream")]})
            for value in (EVENTS if path == "/sse" else [BODY * 64] * 64):
                await send({"type": "http.response.body", "body": value, "more_body": True})
                if path == "/sse":
                    await asyncio.sleep(0.002)
            await send({"type": "http.response.body"})


async def worker(connections):
    tracemalloc.start()
    begin = time.monotonic()
    config = Config(port=0, lifespan="off", limit_concurrency=4 * connections + 16,
                    limit_requests=4 * connections + 16, max_requests=1000000,
                    timeout_keep_alive=600, timeout_shutdown=0.3, timeout_write=1,
                    timeout_ws_close=0.05)
    server = Server(app, config)
    task = asyncio.create_task(server.serve())
    await asyncio.wait_for(server.started.wait(), 5)
    print(json.dumps({"address": server.address[:2], "startup_seconds": time.monotonic() - begin,
                      "config": asdict(config), "sample": snapshot(server)}), flush=True)
    reader = asyncio.StreamReader()
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    try:
        while line := await reader.readline():
            if line.strip() == b"stop":
                begin = time.monotonic()
                server.shutdown()
                await asyncio.wait_for(task, 3)
                print(json.dumps({"shutdown_seconds": time.monotonic() - begin, "sample": snapshot(server)}), flush=True)
                return
            require(line.strip() == b"sample", "invalid profile command")
            print(json.dumps(snapshot(server)), flush=True)
    finally:
        server.shutdown()
        await asyncio.wait_for(task, 3)
        transport.close()


async def response(reader):
    head = await reader.readuntil(b"\r\n\r\n")
    require(head.startswith(b"HTTP/1.1 200 "), "HTTP status")
    headers = dict(line.lower().split(b": ", 1) for line in head.split(b"\r\n")[1:-2])
    if b"content-length" in headers:
        return await reader.readexactly(int(headers[b"content-length"]))
    require(headers.get(b"transfer-encoding") == b"chunked", "stream framing")
    chunks = []
    while size := int(await reader.readline(), 16):
        chunks.append(await reader.readexactly(size))
        require(await reader.readexactly(2) == b"\r\n", "chunk ending")
    require(await reader.readline() == b"\r\n", "stream ending")
    return b"".join(chunks)


async def request(reader, writer, path):
    writer.write(f"GET /{path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    await writer.drain()
    return await response(reader)


async def close(writer):
    writer.close()
    await writer.wait_closed()


async def lane(kind, address, seconds, connections, sample, report):
    values, samples = deque(maxlen=4096), deque(maxlen=256)
    counts = [0] * connections
    report[kind] = data = {"operations": 0, "trends": []}
    started = time.monotonic()
    deadline = started + seconds

    async def client(number):
        if kind == "websocket":
            from websockets.asyncio.client import connect
            async with connect(f"ws://{address[0]}:{address[1]}/ws", compression=None) as link:
                while time.monotonic() < deadline:
                    begin = time.monotonic()
                    payload = number.to_bytes(4, "big") + counts[number].to_bytes(8, "big") + BODY
                    await link.send(payload)
                    require(await link.recv() == payload, "WebSocket payload/order")
                    values.append(time.monotonic() - begin)
                    counts[number] += 1
        else:
            reader, writer = await asyncio.open_connection(*address)
            try:
                while time.monotonic() < deadline:
                    begin = time.monotonic()
                    body = await request(reader, writer, kind)
                    require(body == (BODY if kind == "http" else b"".join(EVENTS)), "HTTP/SSE body/order")
                    values.append(time.monotonic() - begin)
                    counts[number] += 1
            finally:
                await close(writer)

    tasks = [asyncio.create_task(client(number)) for number in range(connections)]
    try:
        async with asyncio.timeout(seconds + 10):
            while any(not task.done() for task in tasks):
                for task in tasks:
                    if task.done():
                        task.result()
                samples.append(await sample())
                data.update(operations=sum(counts), trends=list(samples))
                await asyncio.sleep(0.25)
            await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    elapsed = time.monotonic() - started
    data.update({"operations": sum(counts), "elapsed_seconds": elapsed,
                    "operations_per_second": sum(counts) / elapsed, "latency": latency(values),
                    "trends": list(samples)})
    require(all(counts), "each client must progress")
    require(report[kind]["latency"]["p99_seconds"] <= BUDGETS["p99_seconds"], "latency budget")


def resource_budgets(connections):
    return {"extra_tasks": connections * 12 + 32, "extra_descriptors": connections * 4 + 16,
            "extra_traced_bytes": 32 * 1024**2 + connections * 1024**2,
            "extra_peak_rss_bytes": 128 * 1024**2 + connections * 1024**2}


def check_resources(baseline, samples, connections):
    budgets = resource_budgets(connections)
    for sample in samples:
        require(sample["peak_rss_bytes"] <= baseline["peak_rss_bytes"] + budgets["extra_peak_rss_bytes"], "RSS growth budget")
        require(sample["tasks"] <= baseline["tasks"] + budgets["extra_tasks"], "task budget")
        if baseline["descriptors"] is not None and sample["descriptors"] is not None:
            require(sample["descriptors"] <= baseline["descriptors"] + budgets["extra_descriptors"], "descriptor budget")
        require(sample["traced_bytes"] <= baseline["traced_bytes"] + budgets["extra_traced_bytes"], "live allocation budget")


async def exercise(args, report):
    begin = time.monotonic()
    process = await asyncio.create_subprocess_exec(sys.executable, "-I", str(Path(__file__).resolve()),
                    "--worker", "--connections", str(args.connections), stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE)
    async def read():
        raw = await asyncio.wait_for(process.stdout.readline(), 10)
        require(bool(raw), "server profile process exited")
        return json.loads(raw)
    async def query(command="sample"):
        process.stdin.write(command.encode() + b"\n")
        await process.stdin.drain()
        return await read()
    links = []
    try:
        ready = await read()
        report["startup"] = {"process_to_ready_seconds": time.monotonic() - begin, **ready}
        baseline, address = ready["sample"], ready["address"]
        for _ in range(args.connections):
            reader, writer = await asyncio.open_connection(*address)
            links.append(writer)
            require(await request(reader, writer, "http") == BODY, "idle warmup")
        idle = await query()
        report["idle"] = idle
        report["traced_bytes_per_idle_connection"] = max(0, idle["traced_bytes"] - baseline["traced_bytes"]) / args.connections
        require(idle["server"]["connections"] == args.connections, "idle connection count")
        require(report["traced_bytes_per_idle_connection"] <= BUDGETS["bytes_per_idle_connection"], "idle connection memory budget")
        for writer in links:
            await close(writer)
        links.clear()
        retained = []
        report["retained"] = retained
        for kind in ("http", "sse", "websocket"):
            await lane(kind, address, args.seconds, args.connections, query, report)
            await asyncio.sleep(0.1)
            retained.append(await query())
            check_resources(baseline, report[kind]["trends"], args.connections)
        report["retained"] = retained
        for sample in retained:
            require(sample["server"]["connections"] == 0, "connections released between workloads")
            require(sample["traced_bytes"] <= idle["traced_bytes"] + BUDGETS["retained_growth_bytes"], "retained memory budget")
        # Slow readers leave bodies blocked in bounded transports during cooperative drain.
        for _ in range(min(4, args.connections)):
            _, writer = await asyncio.open_connection(*address)
            links.append(writer)
            writer.write(b"GET /slow HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
        await asyncio.sleep(0.1)
        report["slow_readers"] = await query()
        check_resources(baseline, [report["slow_readers"]], args.connections)
        stopped = await query("stop")
        report["stop"] = stopped
        require(stopped["shutdown_seconds"] <= BUDGETS["shutdown_seconds"], "shutdown budget")
        require(stopped["sample"]["server"]["connections"] == stopped["sample"]["server"]["requests"] == 0, "drained accounting")
        require(await asyncio.wait_for(process.wait(), 3) == 0, "server exit")
    finally:
        for writer in links:
            writer.close()
        await asyncio.gather(*(writer.wait_closed() for writer in links), return_exceptions=True)
        if process.returncode is None:
            process.kill()
        await process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=2, help="duration of each protocol lane (0.1-600)")
    parser.add_argument("--connections", type=int, default=8, help="concurrent clients (1-64)")
    parser.add_argument("--output", type=Path, default=Path("reports/load.json"))
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 0.1 <= args.seconds <= 600 or not 1 <= args.connections <= 64:
        parser.error("seconds must be 0.1-600 and connections 1-64")
    if args.worker:
        asyncio.run(worker(args.connections))
        return
    report = {"schema": 1, "passed": False, "platform": platform.platform(), "machine": platform.machine(),
              "hardware": hardware(),
              "resource_budgets": resource_budgets(args.connections),
              "python": platform.python_version(), "cpus": os.cpu_count(), "seconds_per_lane": args.seconds,
              "clients": args.connections, "budgets": BUDGETS,
              "source": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"])),
              "profile_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        asyncio.run(exercise(args, report))
        report["passed"] = True
    except BaseException as exc:
        report["failure"] = type(exc).__name__
        if isinstance(exc, GateFailure):
            report["gate"] = str(exc)
        raise
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"passed": True, "output": str(args.output),
                      "operations": {kind: report[kind]["operations"] for kind in ("http", "sse", "websocket")}}))


if __name__ == "__main__":
    main()
