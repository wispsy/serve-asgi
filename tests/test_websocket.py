import asyncio
import contextlib
import struct
import unittest

from serve_asgi import ClientDisconnected
import test_server


def frame(opcode, payload=b"", *, final=True, masked=True, rsv=0):
    first = (128 if final else 0) | rsv | opcode
    size = len(payload)
    header = bytes([first, (128 if masked else 0) | (size if size < 126 else 126 if size < 65536 else 127)])
    if size >= 126:
        header += struct.pack("!H" if size < 65536 else "!Q", size)
    if not masked:
        return header + payload
    mask = b"abcd"
    return header + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload))


async def read_frame(reader):
    first, second = await asyncio.wait_for(reader.readexactly(2), 2)
    assert not second & 128
    size = second & 127
    if size == 126:
        size = struct.unpack("!H", await reader.readexactly(2))[0]
    elif size == 127:
        size = struct.unpack("!Q", await reader.readexactly(8))[0]
    return bool(first & 128), first & 15, await reader.readexactly(size)


async def echo(scope, receive, send):
    assert await receive() == {"type": "websocket.connect"}
    await send({"type": "websocket.accept", "subprotocol": scope["subprotocols"][0] if scope["subprotocols"] else None})
    while True:
        event = await receive()
        if event["type"] == "websocket.disconnect":
            return
        key = "text" if "text" in event else "bytes"
        await send({"type": "websocket.send", key: event[key]})


class WebSocketTests(unittest.IsolatedAsyncioTestCase):
    start = test_server.ServerTests.start

    async def connect(self, server, *, protocol=b"", key=b"dGhlIHNhbXBsZSBub25jZQ==", version=b"13"):
        reader, writer = await asyncio.open_connection(*server.address[:2])
        async def close():
            if not writer.is_closing():
                with contextlib.suppress(ConnectionError):
                    writer.write(frame(8, struct.pack("!H", 1000)))
                    await writer.drain()
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
        self.addAsyncCleanup(close)
        writer.write(b"GET /socket?q=1 HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: keep-alive, Upgrade\r\nSec-WebSocket-Key: " + key + b"\r\nSec-WebSocket-Version: " + version + b"\r\n" + (b"Sec-WebSocket-Protocol: " + protocol + b"\r\n" if protocol else b"") + b"\r\n")
        await writer.drain()
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
        return reader, writer, header

    async def test_handshake_and_text_binary_echo(self):
        server, _ = await self.start(echo)
        reader, writer, header = await self.connect(server, protocol=b"chat, other")
        self.assertTrue(header.startswith(b"HTTP/1.1 101"))
        self.assertIn(b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", header)
        self.assertIn(b"sec-websocket-protocol: chat", header)
        for opcode, payload in [(1, "hello ☃".encode()), (2, b""), (2, b"x" * 130)]:
            writer.write(frame(opcode, payload))
            self.assertEqual(await read_frame(reader), (True, opcode, payload))

    async def test_fragmented_unicode_with_interleaved_ping(self):
        server, _ = await self.start(echo)
        reader, writer, _ = await self.connect(server)
        writer.write(frame(1, b"\xe2", final=False) + frame(9, b"ping") + frame(0, b"\x82\xac"))
        self.assertEqual(await read_frame(reader), (True, 10, b"ping"))
        self.assertEqual(await read_frame(reader), (True, 1, "€".encode()))

    async def test_outgoing_fragmentation_preserves_one_message(self):
        server, _ = await self.start(echo, max_chunk_bytes=4)
        reader, writer, _ = await self.connect(server)
        writer.write(frame(1, b"abcdefghij"))
        self.assertEqual(await read_frame(reader), (False, 1, b"abcd"))
        self.assertEqual(await read_frame(reader), (False, 0, b"efgh"))
        self.assertEqual(await read_frame(reader), (True, 0, b"ij"))

    async def test_frame_protocol_errors_and_size_bounds(self):
        server, _ = await self.start(echo, max_ws_message_bytes=16)
        cases = [(frame(1, b"x", masked=False), 1002), (frame(1, b"x", rsv=64), 1002),
                 (frame(3, b"x"), 1002), (frame(9, b"x", final=False), 1002),
                 (frame(0, b"x"), 1002), (frame(1, b"x", final=False) + frame(2, b"x"), 1002),
                 (b"\x81\xfe\x00\x01", 1002), (b"\x81\xff\x80" + b"\0" * 7, 1002),
                 (frame(2, b"x" * 17), 1009), (frame(1, b"x" * 10, final=False) + frame(0, b"x" * 10), 1009)]
        for wire, code in cases:
            reader, writer, _ = await self.connect(server)
            writer.write(wire)
            result = await read_frame(reader)
            self.assertEqual((result[1], struct.unpack("!H", result[2][:2])[0]), (8, code))

    async def test_invalid_utf8_and_close_payloads(self):
        server, _ = await self.start(echo)
        cases = [(frame(1, b"\xff", final=False), 1007),
                 (frame(1, b"\xe2", final=False) + frame(0), 1007),
                 (frame(1, b"\xed\xa0\x80"), 1007), (frame(8, b"x"), 1002),
                 (frame(8, struct.pack("!H", 1005)), 1002),
                 (frame(8, struct.pack("!H", 1015)), 1002),
                 (frame(8, struct.pack("!H", 4000) + b"\xff"), 1007)]
        for wire, code in cases:
            reader, writer, _ = await self.connect(server)
            writer.write(wire)
            self.assertEqual(struct.unpack("!H", (await read_frame(reader))[2][:2])[0], code)

    async def test_invalid_utf8_is_rejected_before_the_declared_frame_is_complete(self):
        server, _ = await self.start(echo)
        reader, writer, _ = await self.connect(server)
        wire = frame(1, b"start\xe2(tail-not-sent")
        writer.write(wire[:6 + len(b"start\xe2(")])
        result = await read_frame(reader)
        self.assertEqual((result[1], struct.unpack("!H", result[2][:2])[0]), (8, 1007))

    async def test_close_code_and_reason_reach_asgi(self):
        events = []
        async def app(scope, receive, send):
            self.assertEqual(scope["asgi"]["spec_version"], "2.5")
            self.assertEqual(scope["type"], "websocket")
            self.assertEqual(scope["query_string"], b"q=1")
            await receive()
            await send({"type": "websocket.accept"})
            events.append(await receive())
        server, _ = await self.start(app)
        reader, writer, _ = await self.connect(server)
        payload = struct.pack("!H", 4001) + "finished ☃".encode()
        writer.write(frame(8, payload))
        self.assertEqual((await read_frame(reader))[2], payload)
        async with asyncio.timeout(1):
            while not events:
                await asyncio.sleep(0)
        self.assertEqual(events[0], {"type": "websocket.disconnect", "code": 4001, "reason": "finished ☃"})

    async def test_empty_close_is_echoed_without_a_reserved_wire_code(self):
        server, _ = await self.start(echo)
        reader, writer, _ = await self.connect(server)
        writer.write(frame(8))
        self.assertEqual(await read_frame(reader), (True, 8, b""))

    async def test_denial_invalid_key_and_version(self):
        async def denied(scope, receive, send):
            await receive()
            await send({"type": "websocket.close", "code": 1008})
        server, _ = await self.start(denied)
        self.assertTrue((await self.connect(server))[2].startswith(b"HTTP/1.1 403"))
        self.assertTrue((await self.connect(server, key=b"invalid"))[2].startswith(b"HTTP/1.1 400"))
        header = (await self.connect(server, version=b"12"))[2]
        self.assertTrue(header.startswith(b"HTTP/1.1 426"))
        self.assertIn(b"sec-websocket-version: 13", header)

    async def test_application_failure_after_accept_is_a_close_not_http_500(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "websocket.accept"})
            raise FileNotFoundError("fixture")
        server, _ = await self.start(app, timeout_ws_close=0.03)
        with self.assertLogs("serve_asgi.websocket", level="ERROR"):
            reader, writer, _ = await self.connect(server)
            result = await read_frame(reader)
            self.assertEqual(struct.unpack("!H", result[2][:2])[0], 1011)
            writer.write(frame(8, result[2]))

    async def test_completed_close_raises_os_error_on_send(self):
        finished = asyncio.Event()
        async def app(scope, receive, send):
            await receive()
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1000, "reason": "done"})
            with self.assertRaises(ClientDisconnected):
                await send({"type": "websocket.send", "text": "late"})
            finished.set()
        server, _ = await self.start(app)
        reader, writer, _ = await self.connect(server)
        result = await read_frame(reader)
        writer.write(frame(8, result[2]))
        await asyncio.wait_for(finished.wait(), 1)

    async def test_heartbeat_and_missing_pong_are_bounded(self):
        server, _ = await self.start(echo, timeout_ws_ping=0.03, timeout_ws_pong=0.03, timeout_ws_close=0.03)
        reader, writer, _ = await self.connect(server)
        first = await read_frame(reader)
        self.assertEqual(first[1], 9)
        writer.write(frame(10, first[2]))
        second = await read_frame(reader)
        self.assertEqual(second[1], 9)
        closing = await read_frame(reader)
        self.assertEqual((closing[1], struct.unpack("!H", closing[2][:2])[0]), (8, 1001))
        writer.write(frame(8, closing[2]))

    async def test_shutdown_cleans_a_saturated_queue_and_application(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def app(scope, receive, send):
            await receive()
            await send({"type": "websocket.accept"})
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        server, task = await self.start(app, max_ws_queue=1, timeout_ws_close=0.03)
        reader, writer, _ = await self.connect(server)
        await entered.wait()
        writer.write(frame(1, b"one") + frame(1, b"two") + frame(1, b"three"))
        await writer.drain()
        await asyncio.sleep(0.01)
        server.shutdown()
        closing = await read_frame(reader)
        self.assertEqual(struct.unpack("!H", closing[2][:2])[0], 1001)
        writer.write(frame(8, closing[2]))
        await asyncio.wait_for(task, 1)
        self.assertTrue(cancelled.is_set())
        self.assertFalse(server._tasks)
