"""Reproducible malformed HTTP/WebSocket and ingress security qualification."""

import argparse
import asyncio
import contextlib
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import random
import struct
import subprocess
import tempfile

from serve_asgi import Config, Server

CORPUS = Path(__file__).resolve().parents[1] / "tests/security/http.json"
SUFFIX = b"GET /smuggled HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"


class Probe:
    def __init__(self):
        self.started = self.completed = self.messages = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.accept"})
            while (await receive())["type"] != "websocket.disconnect":
                self.messages += 1
            return
        if scope["path"] != "/healthz":
            self.started += 1
        while (await receive()).get("more_body", False):
            pass
        if scope["path"] != "/healthz":
            self.completed += 1
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": b"ok"})


@asynccontextmanager
async def target(app=None, **options):
    app = app or Probe()
    server = Server(app, Config(**({"port": 0, "lifespan": "off", "timeout_request": 0.2,
                    "timeout_body": 0.2, "timeout_shutdown": 0.1, "timeout_ws_close": 0.01,
                    "max_ws_message_bytes": 64, "limit_concurrency": 8} | options)))
    task = asyncio.create_task(server.serve())
    await asyncio.wait_for(server.started.wait(), 2)
    try:
        yield server, app
    finally:
        server.shutdown()
        await asyncio.wait_for(task, 2)
        assert server.status.connections == 0 and server.status.requests == 0


def http_cases(seed, count):
    yield from json.loads(CORPUS.read_text())
    randomizer = random.Random(seed)
    forbidden = [value for value in range(32) if value not in (9, 10, 13)] + [127]
    for index in range(count):
        choice = randomizer.randrange(4)
        marker = "".join(randomizer.choice("abcdef0123456789") for _ in range(randomizer.randrange(1, 40)))
        if choice == 0:
            fields = ["Content-Length: " + marker + "x"]
        elif choice == 1:
            fields = ["X-Test: " + marker + chr(randomizer.choice(forbidden))]
        elif choice == 2:
            fields = ["Content-Length: 0", "Content-Length: " + str(randomizer.randrange(1, 100))]
        else:
            fields = ["Transfer-Encoding: chunked", "Content-Length: " + str(randomizer.randrange(0, 100))]
        yield {"id": f"seed-{seed}-{index}", "headers": fields, "body": "", "before_app": True, "ingress": False}


def wire(case):
    return (b"POST /probe HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n" +
            "\r\n".join(case["headers"]).encode("latin1") + b"\r\n\r\n" + case["body"].encode("latin1") + SUFFIX)


async def exchange(address, data):
    reader, writer = await asyncio.open_connection(*address)
    try:
        writer.write(data)
        await writer.drain()
        result = await asyncio.wait_for(reader.read(65536), 2)
        # Framing failures must close the connection, not leave a pipelined request alive.
        while True:
            extra = await asyncio.wait_for(reader.read(65536), 2)
            if not extra:
                break
            result += extra
        return result
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


async def http_security(seed, count, *, nginx=None):
    completed = 0
    async with target() as (server, probe):
        for case in http_cases(seed, count):
            started, accepted = probe.started, probe.completed
            response = await exchange(server.address[:2], wire(case))
            status = int(response.split(b" ", 2)[1])
            assert 400 <= status <= 599, case["id"]
            assert probe.completed == accepted, case["id"]
            if case["before_app"]:
                assert probe.started == started, case["id"]
            completed += 1
        ingress_count = 0
        if nginx is not None:
            from prettynb_profile import Ingress
            with tempfile.TemporaryDirectory(prefix="asgi-security-", dir="/tmp") as temporary:
                # nginx readiness is blocking; the backend keeps running on this event loop.
                ingress = Ingress(nginx, server.address[:2], Path(temporary) / "ingress")
                await asyncio.to_thread(ingress.__enter__)
                try:
                    for case in json.loads(CORPUS.read_text()):
                        if case["ingress"]:
                            before = probe.completed
                            response = await exchange(ingress.address, wire(case))
                            assert 400 <= int(response.split(b" ", 2)[1]) <= 599, case["id"]
                            assert probe.completed == before, case["id"]
                            ingress_count += 1
                finally:
                    await asyncio.to_thread(ingress.__exit__, None, None, None)
    return {"direct_rejections": completed, "ingress_rejections": ingress_count,
            "corpus_sha256": hashlib.sha256(CORPUS.read_bytes()).hexdigest()}


def frame(opcode, payload=b"", *, masked=True, final=True, reserved=0, mask=b"abcd"):
    assert len(payload) < 126
    header = bytes([(128 if final else 0) | reserved | opcode, (128 if masked else 0) | len(payload)])
    return header + (mask + bytes(value ^ mask[index % 4] for index, value in enumerate(payload)) if masked else payload)


def websocket_cases(seed, count):
    randomizer = random.Random(seed)
    for index in range(count):
        payload = randomizer.randbytes(randomizer.randrange(0, 32))
        mask = randomizer.randbytes(4)
        choice = index % 6
        if choice == 0:
            data, code = frame(randomizer.choice((3, 4, 5, 6, 7, 11, 12, 13, 14, 15)), payload, mask=mask), 1002
        elif choice == 1:
            data, code = frame(2, payload, masked=False), 1002
        elif choice == 2:
            data, code = frame(9, payload, final=False, mask=mask), 1002
        elif choice == 3:
            data, code = frame(2, payload, reserved=randomizer.choice((16, 32, 64)), mask=mask), 1002
        elif choice == 4:
            data, code = frame(1, b"\xff", mask=mask), 1007
        else:
            data, code = frame(2, b"x" * 65, mask=mask), 1009
        yield data, code


async def websocket_security(seed, count):
    async with target() as (server, probe):
        for index, (data, expected) in enumerate(websocket_cases(seed, count)):
            reader, writer = await asyncio.open_connection(*server.address[:2])
            try:
                writer.write(b"GET /socket HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
                assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 101")
                writer.write(data)
                await writer.drain()
                first, length = await asyncio.wait_for(reader.readexactly(2), 2)
                payload = await asyncio.wait_for(reader.readexactly(length), 2)
                assert first == 0x88 and struct.unpack("!H", payload[:2])[0] == expected, (seed, index)
                assert probe.messages == 0, (seed, index)
            finally:
                writer.close()
                with contextlib.suppress(OSError):
                    await writer.wait_closed()
    return {"malformed_frames": count, "application_messages": 0}


async def run(seed, count, nginx=None, reference=False):
    report = {"seed": seed, "mutations": count, "http": await http_security(seed, count, nginx=nginx),
              "websocket": await websocket_security(seed, count)}
    try:
        report["source_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        report["source_commit"] = None
    if reference:
        from http_profile import exercise
        own, comparison = await exercise(), await exercise("uvicorn")
        assert own == comparison
        report["differential_http_cases"] = len(own)
        from compare_websocket import exercise as websocket_exercise
        assert await websocket_exercise("serve-asgi") == await websocket_exercise("uvicorn")
        report["differential_websocket"] = "matched"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--cases", type=int, default=64)
    parser.add_argument("--nginx", type=Path)
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    if not 1 <= arguments.cases <= 10000:
        parser.error("cases must be between 1 and 10000")
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(run(arguments.seed, arguments.cases, arguments.nginx, arguments.reference))
    except Exception as error:
        arguments.output.write_text(json.dumps({"seed": arguments.seed, "mutations": arguments.cases,
                                               "failure_type": type(error).__name__}, indent=2) + "\n")
        raise
    arguments.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
