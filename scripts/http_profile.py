"""Shared wire-level fixture for the foundation and an optional reference server."""

import asyncio
import contextlib
import json
import http.client
import io
import logging


async def application(scope, receive, send):
    if scope["type"] == "lifespan":
        scope["state"]["ready"] = True
        for phase in ("startup", "shutdown"):
            await receive()
            await send({"type": f"lifespan.{phase}.complete"})
        return
    body = bytearray()
    while True:
        event = await receive()
        body.extend(event.get("body", b""))
        if not event.get("more_body", False):
            break
    if scope["path"] == "/error":
        raise FileNotFoundError("fixture resource")
    if scope["path"] == "/empty":
        await send({"type": "http.response.start", "status": 204})
        await send({"type": "http.response.body"})
        return
    payload = json.dumps({
        "method": scope["method"], "path": scope["path"], "query": scope["query_string"].hex(),
        "body": body.hex(), "ready": scope["state"]["ready"],
        "cookies": [v.decode("latin1") for k, v in scope["headers"] if k == b"cookie"],
    }, sort_keys=True).encode()
    fields = [(b"content-type", b"application/json"),
        (b"set-cookie", b"one=1"), (b"set-cookie", b"two=2"),
    ]
    if scope["path"] != "/stream":
        fields.append((b"content-length", str(len(payload)).encode()))
    await send({"type": "http.response.start", "status": 200, "headers": fields})
    middle = len(payload) // 2
    await send({"type": "http.response.body", "body": payload[:middle], "more_body": True})
    await send({"type": "http.response.body", "body": payload[middle:]})


async def exercise(backend="serve-asgi"):
    if backend == "serve-asgi":
        from serve_asgi import Config, Server
        server = Server(application, Config(port=0, lifespan="on"))
        task = asyncio.create_task(server.serve())
        await asyncio.wait_for(server.started.wait(), 5)
        address = server.address[:2]
    else:
        import uvicorn
        server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=0, lifespan="on", log_level="critical", loop="asyncio", http="h11"))
        task = asyncio.create_task(server.serve())
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("reference server exited before startup")
                await asyncio.sleep(0.01)
        address = server.servers[0].sockets[0].getsockname()[:2]
    cases = [
        ("get", b"GET / HTTP/1.1\r\nHost: localhost\r\n", b""),
        ("post", b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\n", b"hello"),
        ("unicode", b"GET /caf%C3%A9?q=%FF HTTP/1.1\r\nHost: localhost\r\n", b""),
        ("cookies", b"GET / HTTP/1.1\r\nHost: localhost\r\nCookie: one=1\r\nCookie: two=2\r\n", b""),
        ("head", b"HEAD / HTTP/1.1\r\nHost: localhost\r\n", b""),
        ("empty", b"GET /empty HTTP/1.1\r\nHost: localhost\r\n", b""),
        ("chunked", b"POST / HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\n", b"2\r\nhe\r\n3\r\nllo\r\n0\r\n\r\n"),
        ("continue", b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\nExpect: 100-continue\r\n", b"hello"),
        ("stream", b"GET /stream HTTP/1.1\r\nHost: localhost\r\n", b""),
    ]
    rows = []
    try:
        for name, headers, body in cases:
            reader, writer = await asyncio.open_connection(*address)
            try:
                wire = headers + b"Connection: close\r\n\r\n" + body
                for offset in range(0, len(wire), 7):
                    writer.write(wire[offset:offset + 7])
                    await writer.drain()
                    await asyncio.sleep(0)
                response = await asyncio.wait_for(reader.read(), 5)
                class Socket:
                    def makefile(self, *args):
                        return io.BytesIO(response)
                parsed = http.client.HTTPResponse(Socket(), method="HEAD" if name == "head" else "GET")
                parsed.begin()
                status, payload = parsed.status, parsed.read()
                values = parsed.headers.get_all("set-cookie", [])
                assert status == (204 if name == "empty" else 200)
                if name in ("head", "empty"):
                    assert not payload
                else:
                    data = json.loads(payload)
                    assert data["body"] == (b"hello" if name == "chunked" else body).hex() and data["ready"] is True
                    if name == "cookies":
                        assert data["cookies"] == ["one=1", "two=2"]
                rows.append({"case": name, "status": status, "body": payload.decode(), "set-cookie": values})
            finally:
                writer.close()
                with contextlib.suppress(ConnectionError):
                    await writer.wait_closed()
        return rows
    finally:
        if backend == "serve-asgi":
            server.shutdown()
        else:
            server.should_exit = True
        await asyncio.wait_for(task, 5)
