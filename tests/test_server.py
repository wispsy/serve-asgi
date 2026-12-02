import asyncio
import contextlib
import socket
import struct
import unittest

from serve_asgi import ClientDisconnected, Config, LifespanError, Server


async def respond(scope, receive, send):
    await send({"type": "http.response.start", "status": 200})
    await send({"type": "http.response.body", "body": b"hello"})


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, app=respond, **overrides):
        config = Config(**({"port": 0, "lifespan": "off", "timeout_request": 1, "timeout_shutdown": 0.05} | overrides))
        server = Server(app, config)
        task = asyncio.create_task(server.serve())
        await asyncio.wait_for(server.started.wait(), 2)

        async def stop():
            server.shutdown()
            await asyncio.wait_for(task, 2)

        self.addAsyncCleanup(stop)
        return server, task

    async def request(self, server, chunks):
        reader, writer = await asyncio.open_connection(*server.address[:2])
        try:
            wire = b"".join(chunks)
            if b"connection:" not in wire.partition(b"\r\n\r\n")[0].lower():
                wire = wire.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n", 1)
            chunks = [wire[i:i + 7] for i in range(0, len(wire), 7)] if len(chunks) > 1 else [wire]
            for chunk in chunks:
                writer.write(chunk)
                await writer.drain()
                await asyncio.sleep(0)
            return await asyncio.wait_for(reader.read(), 2)
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    async def test_fragmented_body_scope_and_header_preservation(self):
        scopes = []

        async def app(scope, receive, send):
            scopes.append(scope)
            request = await receive()
            self.assertFalse(request["more_body"])
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": request["body"]})

        server, _ = await self.start(app)
        response = await self.request(server, [b"POST /caf%C3%A9?q=%FF HTTP/1.1\r\nHo", b"st: localhost\r\nX-A: one\r\nX-A: two\r\nContent-Length: 5\r\n\r\nhe", b"llo"])
        self.assertTrue(response.startswith(b"HTTP/1.1 200"))
        self.assertTrue(response.endswith(b"\r\n\r\nhello"))
        self.assertEqual(scopes[0]["path"], "/café")
        self.assertEqual(scopes[0]["query_string"], b"q=%FF")
        self.assertEqual([v for k, v in scopes[0]["headers"] if k == b"x-a"], [b"one", b"two"])
        self.assertEqual(len(scopes[0]["client"]), 2)

    async def test_reject_bad_or_unsupported_requests_before_application(self):
        async def forbidden(*args):
            self.fail("rejected request reached application")

        server, _ = await self.start(forbidden, max_body_bytes=4)
        requests = [
            (b"GET / HTTP/1.1\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\nx", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nContent-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\nx", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nContent-Length: +1\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\n\r\n", 413),
            (b"GET / HTTP/1.1\r\nHost: a\r\nExpect: unsupported\r\n\r\n", 417),
            (b"GET / HTTP/1.1\r\nHost: a\r\nUpgrade: unsupported\r\n\r\n", 501),
            (b"GET / HTTP/1.0\r\nHost: a\r\n\r\n", 505),
            (b"GET ftp://host/ HTTP/1.1\r\nHost: a\r\n\r\n", 400),
            (b"GET /bad%XX HTTP/1.1\r\nHost: a\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: bad host\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\n folded\r\n\r\n", 400),
            (b"GET / HTTP/1.1\r\nHost: a\r\nX-Test: bad\rvalue\r\n\r\n", 400),
        ]
        for request, status in requests:
            with self.subTest(request=request):
                response = await self.request(server, [request])
                self.assertTrue(response.startswith(f"HTTP/1.1 {status} ".encode()), response)

    async def test_header_budget_and_slow_header_timeout(self):
        server, _ = await self.start(max_header_bytes=128, timeout_request=0.05)
        response = await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\nX-Test: " + b"x" * 200 + b"\r\n\r\n"])
        self.assertTrue(response.startswith(b"HTTP/1.1 431"))
        response = await self.request(server, [b"GET / HTTP/1.1\r\nHost:"])
        self.assertTrue(response.startswith(b"HTTP/1.1 408"))

    async def test_incomplete_body_on_half_closed_connection(self):
        async def consuming(scope, receive, send):
            await receive()
            await respond(scope, receive, send)
        server, _ = await self.start(consuming)
        reader, writer = await asyncio.open_connection(*server.address[:2])
        writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 3\r\n\r\nx")
        await writer.drain()
        writer.write_eof()
        self.assertTrue((await asyncio.wait_for(reader.read(), 1)).startswith(b"HTTP/1.1 400"))
        writer.close()
        await writer.wait_closed()

    async def test_streamed_close_delimited_response_and_single_request(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": [(b"transfer-encoding", b"chunked")]})
            await send({"type": "http.response.body", "body": b"one", "more_body": True})
            await asyncio.sleep(0)
            await send({"type": "http.response.body", "body": b"two"})

        server, _ = await self.start(app)
        response = await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n" * 2])
        self.assertEqual(response.count(b"HTTP/1.1"), 1)
        self.assertTrue(response.endswith(b"\r\n\r\nonetwo"))
        self.assertNotIn(b"transfer-encoding", response.lower())
        self.assertIn(b"connection: close", response)

    async def test_head_and_bodyless_statuses(self):
        for method, status in [("HEAD", 200), ("GET", 204), ("GET", 205), ("GET", 304)]:
            async def app(scope, receive, send):
                await send({"type": "http.response.start", "status": status, "headers": [(b"content-length", b"5")]})
                await send({"type": "http.response.body", "body": b"hello"})

            server, _ = await self.start(app)
            response = await self.request(server, [f"{method} / HTTP/1.1\r\nHost: a\r\n\r\n".encode()])
            self.assertEqual(response.partition(b"\r\n\r\n")[2], b"")
            self.assertEqual(response.count(b"content-length"), 0 if status == 204 else 1)
            if status == 205:
                self.assertIn(b"content-length: 0", response)

    async def test_invalid_application_response_is_500_before_headers(self):
        cases = [
            [{"type": "http.response.body", "body": b"x"}],
            [{"type": "http.response.start", "status": 99}],
            [{"type": "http.response.start", "status": 200, "headers": [(b"x", b"bad\r\nvalue")]}],
            [{"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]}, {"type": "http.response.body", "body": b"x"}],
            [{"type": "http.response.start", "status": 200, "trailers": True}],
            [{"type": "http.response.start", "status": 200}],
        ]
        for events in cases:
            async def app(scope, receive, send):
                for event in events:
                    await send(event)

            server, _ = await self.start(app)
            with self.assertLogs("serve_asgi.server", level="ERROR"):
                response = await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"])
            self.assertTrue(response.startswith(b"HTTP/1.1 500"))

    async def test_application_os_error_is_reported_as_500(self):
        for error in (FileNotFoundError, ConnectionError, ConnectionResetError):
            async def app(*args):
                raise error("application resource unavailable")

            server, _ = await self.start(app)
            with self.subTest(error=error), self.assertLogs("serve_asgi.server", level="ERROR"):
                response = await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"])
            self.assertTrue(response.startswith(b"HTTP/1.1 500"))

    async def test_socket_reset_during_body_read_is_a_quiet_disconnect(self):
        async def forbidden(scope, receive, send):
            await receive()
            self.fail("incomplete request body was delivered")

        server, _ = await self.start(forbidden)
        with self.assertNoLogs("serve_asgi.server", level="ERROR"):
            _, writer = await asyncio.open_connection(*server.address[:2])
            writer.write(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\n\r\nx")
            await writer.drain()
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            writer.transport.abort()
            async with asyncio.timeout(1):
                while server._tasks:
                    await asyncio.sleep(0.01)
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    async def test_completed_response_has_disconnect_receive_and_send_error(self):
        async def app(scope, receive, send):
            await respond(scope, receive, send)
            self.assertEqual(await receive(), {"type": "http.disconnect"})
            with self.assertRaises(ClientDisconnected):
                await send({"type": "http.response.body", "body": b"extra"})

        server, _ = await self.start(app)
        self.assertTrue((await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"])).endswith(b"hello"))

    async def test_lifespan_state_is_shallow_copied_per_request(self):
        resource = object()
        states = []

        async def app(scope, receive, send):
            if scope["type"] == "lifespan":
                scope["state"]["resource"] = resource
                for phase in ("startup", "shutdown"):
                    await receive()
                    await send({"type": f"lifespan.{phase}.complete"})
            else:
                states.append(scope["state"])
                self.assertIs(scope["state"]["resource"], resource)
                self.assertNotIn("request-only", scope["state"])
                scope["state"]["request-only"] = True
                await respond(scope, receive, send)

        server, _ = await self.start(app, lifespan="on")
        for _ in range(2):
            await self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"])
        self.assertIsNot(states[0], states[1])

    async def test_concurrency_limit_closes_excess_connections(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def app(scope, receive, send):
            entered.set()
            await release.wait()
            await respond(scope, receive, send)

        server, _ = await self.start(app, limit_concurrency=1)
        first = asyncio.create_task(self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"]))
        await asyncio.wait_for(entered.wait(), 1)
        reader, writer = await asyncio.open_connection(*server.address[:2])
        try:
            self.assertEqual(await asyncio.wait_for(reader.read(), 1), b"")
        finally:
            writer.close()
            await writer.wait_closed()
            release.set()
        self.assertTrue((await first).endswith(b"hello"))

    async def test_shutdown_cancels_inflight_application_after_drain_deadline(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def app(*args):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        server, task = await self.start(app)
        request = asyncio.create_task(self.request(server, [b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"]))
        await asyncio.wait_for(entered.wait(), 1)
        server.shutdown()
        await asyncio.wait_for(task, 1)
        await request
        self.assertTrue(cancelled.is_set())
        self.assertFalse(server._tasks)

    async def test_startup_failure_never_opens_listener(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "lifespan.startup.failed", "message": "unavailable"})

        server = Server(app, Config(port=0))
        with self.assertRaises(LifespanError):
            await server.serve()
        self.assertFalse(server.started.is_set())
        self.assertIsNone(server.address)
