import asyncio
import contextlib
import hashlib
from pathlib import Path
import tempfile
import tracemalloc
import unittest

from serve_asgi import ClientDisconnected
import test_server


async def echo(scope, receive, send):
    data = bytearray()
    while True:
        event = await receive()
        data.extend(event.get("body", b""))
        if not event.get("more_body", False):
            break
    payload = scope["path"].encode() + b":" + data
    await send({"type": "http.response.start", "status": 200})
    await send({"type": "http.response.body", "body": payload})


async def response(reader, *, head=False):
    header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
    status = int(header.split(b" ", 2)[1])
    fields = {}
    for line in header.split(b"\r\n")[1:-2]:
        key, _, value = line.partition(b":")
        fields[key.lower()] = value.strip()
    payload, trailers = bytearray(), []
    if not head and status not in (204, 205, 304):
        if b"content-length" in fields:
            payload.extend(await reader.readexactly(int(fields[b"content-length"])))
        elif fields.get(b"transfer-encoding") == b"chunked":
            while True:
                length = int((await reader.readuntil(b"\r\n"))[:-2], 16)
                if length == 0:
                    while (line := await reader.readuntil(b"\r\n")) != b"\r\n":
                        trailers.append(line[:-2])
                    break
                payload.extend(await reader.readexactly(length))
                assert await reader.readexactly(2) == b"\r\n"
        else:
            payload.extend(await reader.read())
    return status, fields, bytes(payload), trailers


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    start = test_server.ServerTests.start

    async def connect(self, server):
        reader, writer = await asyncio.open_connection(*server.address[:2])
        async def close():
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
        self.addAsyncCleanup(close)
        return reader, writer

    async def test_ordered_pipeline_and_incremental_chunked_request(self):
        sizes = []
        async def app(scope, receive, send):
            async def measured():
                event = await receive()
                sizes.append(len(event.get("body", b"")))
                return event
            await echo(scope, measured, send)
        server, _ = await self.start(app, max_chunk_bytes=2)
        reader, writer = await self.connect(server)
        wire = (b"POST /first HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n"
                b'3;name="a;b"\r\nabc\r\n2\r\nde\r\n0\r\nx-check: yes\r\n\r\n'
                b"GET /second HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n")
        for byte in wire:
            writer.write(bytes([byte]))
            await writer.drain()
            await asyncio.sleep(0)
        first, second = await response(reader), await response(reader)
        self.assertEqual(first[2], b"/first:abcde")
        self.assertEqual(second[2], b"/second:")
        self.assertLessEqual(max(sizes), 2)
        self.assertEqual(await reader.read(), b"")

    async def test_malformed_chunks_and_forbidden_trailers_close_connection(self):
        server, _ = await self.start(echo, max_body_bytes=8, max_trailer_bytes=32)
        cases = [(b"Z\r\n", 400), (b"9\r\n", 413),
                 (b"1\r\nxXX", 400), (b"0\r\nHost: forged\r\n\r\n", 400),
                 (b"0\r\nx-long: " + b"x" * 40 + b"\r\n\r\n", 431)]
        for body, status in cases:
            reader, writer = await self.connect(server)
            writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n" + body)
            await writer.drain()
            self.assertEqual((await response(reader))[0], status)
            self.assertEqual(await reader.read(), b"")

    async def test_expect_continue_is_emitted_only_when_body_is_consumed(self):
        server, _ = await self.start(echo)
        reader, writer = await self.connect(server)
        writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 3\r\nExpect: 100-continue\r\nConnection: close\r\n\r\n")
        await writer.drain()
        self.assertEqual(await reader.readuntil(b"\r\n\r\n"), b"HTTP/1.1 100 Continue\r\n\r\n")
        writer.write(b"abc")
        self.assertEqual((await response(reader))[2], b"/:abc")

        async def deny(scope, receive, send):
            await send({"type": "http.response.start", "status": 403, "headers": [(b"content-length", b"0")]})
            await send({"type": "http.response.body"})
        denied, _ = await self.start(deny)
        reader, writer = await self.connect(denied)
        writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 3\r\nExpect: 100-continue\r\n\r\n")
        status, fields, _, _ = await response(reader)
        self.assertEqual(status, 403)
        self.assertEqual(fields[b"connection"], b"close")

    async def test_unconsumed_body_is_drained_before_next_request(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"0")]})
            await send({"type": "http.response.body"})
        server, _ = await self.start(app)
        reader, writer = await self.connect(server)
        writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 3\r\n\r\nabcGET /next HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n")
        self.assertEqual((await response(reader))[0], 200)
        self.assertEqual((await response(reader))[0], 200)

    async def test_absolute_and_asterisk_targets(self):
        scopes = []
        async def app(scope, receive, send):
            scopes.append(scope)
            await echo(scope, receive, send)
        server, _ = await self.start(app)
        reader, writer = await self.connect(server)
        writer.write(b"GET http://actual.example/path?q=1 HTTP/1.1\r\nHost: ignored.example\r\n\r\nOPTIONS * HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n")
        self.assertEqual((await response(reader))[2], b"/path:")
        self.assertEqual((await response(reader))[2], b"*:")
        self.assertEqual(dict(scopes[0]["headers"])[b"host"], b"actual.example")
        self.assertEqual(scopes[0]["query_string"], b"q=1")

    async def test_streaming_is_flushed_before_application_finishes(self):
        release = asyncio.Event()
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"one", "more_body": True})
            await release.wait()
            await send({"type": "http.response.body", "body": b"two"})
        server, _ = await self.start(app)
        reader, writer = await self.connect(server)
        writer.write(b"GET / HTTP/1.1\r\nHost: a\r\n\r\n")
        header = await reader.readuntil(b"\r\n\r\n")
        self.assertIn(b"transfer-encoding: chunked", header)
        self.assertEqual(await reader.readexactly(8), b"3\r\none\r\n")
        release.set()
        self.assertEqual(await reader.readexactly(13), b"3\r\ntwo\r\n0\r\n\r\n")

    async def test_sse_response_outlives_request_read_deadline(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
            await send({"type": "http.response.body", "body": b"data: one\n\n", "more_body": True})
            await asyncio.sleep(0.1)
            await send({"type": "http.response.body", "body": b"data: two\n\n"})
        server, _ = await self.start(app, timeout_request=0.05, timeout_response=2)
        reader, writer = await self.connect(server)
        writer.write(b"GET / HTTP/1.1\r\nHost: a\r\n\r\n")
        self.assertEqual((await response(reader))[2], b"data: one\n\ndata: two\n\n")

    async def test_response_trailers_and_head_framing(self):
        async def app(scope, receive, send):
            if scope["method"] == "HEAD":
                await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"3")]})
                await send({"type": "http.response.body", "body": b"abc"})
            else:
                await send({"type": "http.response.start", "status": 200, "trailers": True})
                await send({"type": "http.response.body", "body": b"abc"})
                await send({"type": "http.response.trailers", "headers": [(b"x-digest", b"example")]})
        server, _ = await self.start(app, max_requests=2)
        reader, writer = await self.connect(server)
        writer.write(b"HEAD / HTTP/1.1\r\nHost: a\r\n\r\nGET / HTTP/1.1\r\nHost: a\r\nTE: trailers\r\n\r\n")
        self.assertEqual((await response(reader, head=True))[2], b"")
        result = await response(reader)
        self.assertEqual(result[2:], (b"abc", [b"x-digest: example"]))
        self.assertEqual(result[1][b"connection"], b"close")
        self.assertEqual(await reader.read(), b"")

    async def test_idle_timeout_closes_without_a_second_error_response(self):
        server, _ = await self.start(echo, timeout_keep_alive=0.03)
        reader, writer = await self.connect(server)
        writer.write(b"GET / HTTP/1.1\r\nHost: a\r\n\r\n")
        await response(reader)
        self.assertEqual(await asyncio.wait_for(reader.read(), 1), b"")

    async def test_disconnect_is_observed_without_eating_pipeline_bytes(self):
        observed = asyncio.Event()
        async def app(scope, receive, send):
            await receive()
            self.assertEqual(await receive(), {"type": "http.disconnect"})
            with self.assertRaises(ClientDisconnected):
                await send({"type": "http.response.start", "status": 200})
            observed.set()
        server, _ = await self.start(app)
        reader, writer = await self.connect(server)
        writer.write(b"GET / HTTP/1.1\r\nHost: a\r\n\r\nGET /queued HTTP/1.1\r\nHost: a\r\n\r\n")
        await writer.drain()
        writer.write_eof()
        await asyncio.wait_for(observed.wait(), 1)

    async def test_file_transfer_uses_bounded_chunks_and_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "large.bin"
            with path.open("wb") as output:
                for _ in range(64):
                    output.write(b"x" * 65_536)
            async def app(scope, receive, send):
                await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(path.stat().st_size).encode())]})
                with path.open("rb") as source:
                    while chunk := source.read(65_536):
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body"})
            server, _ = await self.start(app)
            reader, writer = await self.connect(server)
            tracemalloc.start()
            try:
                writer.write(b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n")
                await reader.readuntil(b"\r\n\r\n")
                digest, count = hashlib.sha256(), 0
                while chunk := await reader.read(65_536):
                    digest.update(chunk)
                    count += len(chunk)
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            expected = hashlib.sha256()
            for _ in range(64):
                expected.update(b"x" * 65_536)
            self.assertEqual((count, digest.digest()), (4_194_304, expected.digest()))
            self.assertLess(peak, 2_097_152)
