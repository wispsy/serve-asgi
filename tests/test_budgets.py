import asyncio
import contextlib
import socket
import ssl
import unittest

from serve_asgi import ClientDisconnected, Config, Server
from serve_asgi.http import Body


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, app, *, tls=None, observer=None, **overrides):
        config = Config(**({"port": 0, "lifespan": "off", "timeout_shutdown": 0.04} | overrides))
        server = Server(app, config, ssl_context=tls, observer=observer)
        task = asyncio.create_task(server.serve())
        async def stop():
            server.shutdown()
            await asyncio.wait_for(task, 2)
        self.addAsyncCleanup(stop)
        await asyncio.wait_for(server.started.wait(), 1)
        return server, task

    async def connect(self, server, request=b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n"):
        reader, writer = await asyncio.open_connection(*server.address[:2])
        async def close():
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        self.addAsyncCleanup(close)
        if request:
            writer.write(request)
            await writer.drain()
        return reader, writer

    async def test_global_application_budget_and_redacted_correlation(self):
        entered, release = asyncio.Event(), asyncio.Event()
        scopes, events = [], []
        async def app(scope, receive, send):
            scopes.append(scope)
            entered.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body"})
        server, task = await self.start(app, limit_requests=1, observer=events.append)
        reader, _ = await self.connect(server, b"GET /private?secret HTTP/1.1\r\nHost: a\r\nAuthorization: secret\r\nConnection: close\r\n\r\n")
        await entered.wait()
        excess, _ = await self.connect(server)
        self.assertTrue((await asyncio.wait_for(excess.read(), 1)).startswith(b"HTTP/1.1 503"))
        self.assertEqual(server.status.requests, 1)
        self.assertEqual(len(scopes), 1)
        self.assertNotIn("secret", repr(events))
        correlation = scopes[0]["extensions"]["serve_asgi.correlation"]
        started = next(event for event in events if event.name == "request.started")
        self.assertEqual(correlation["request_id"], started.request_id)
        release.set()
        self.assertTrue((await reader.read()).startswith(b"HTTP/1.1 200"))
        server.shutdown()
        self.assertFalse(server.status.ready)
        self.assertTrue(server.status.live)
        self.assertTrue(server.status.draining)
        await task
        self.assertFalse(server.status.live)
        self.assertEqual((server.status.connections, server.status.requests), (0, 0))

    async def test_handshakes_share_admission_and_shutdown_deadline(self):
        async def forbidden(*args):
            self.fail("incomplete TLS handshake reached application")
        server, task = await self.start(forbidden, tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), limit_concurrency=2, timeout_tls_handshake=10)
        await self.connect(server, b"")
        await self.connect(server, b"")
        excess, _ = await self.connect(server, b"")
        self.assertEqual(await asyncio.wait_for(excess.read(), 1), b"")
        self.assertEqual(server.status.connections, 2)
        self.assertEqual(server.status.rejected, 1)
        started = asyncio.get_running_loop().time()
        server.shutdown()
        await asyncio.wait_for(task, 0.5)
        self.assertLess(asyncio.get_running_loop().time() - started, 0.3)
        self.assertEqual(server.status.connections, 0)
        self.assertFalse(server._tasks)

    async def test_body_has_independent_total_deadline(self):
        async def app(scope, receive, send):
            await receive()
        server, _ = await self.start(app, timeout_request=2, timeout_body=0.02)
        reader, _ = await self.connect(server, b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 2\r\n\r\nx")
        self.assertTrue((await asyncio.wait_for(reader.read(), 1)).startswith(b"HTTP/1.1 408"))

    async def test_slow_reader_bounds_write_buffer_and_application_lifetime(self):
        finished = asyncio.Event()
        observed = []
        async def app(scope, receive, send):
            writer = next(iter(server._writers))
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            try:
                await send({"type": "http.response.start", "status": 200})
                for _ in range(4096):
                    await send({"type": "http.response.body", "body": b"x" * 8192, "more_body": True})
                    observed.append(writer.transport.get_write_buffer_size())
                self.fail("slow reader did not apply backpressure")
            except ClientDisconnected:
                finished.set()
                raise
        server, task = await self.start(app, timeout_write=0.03, timeout_response=5, max_chunk_bytes=8192, write_buffer_bytes=8192)
        reader, _ = await self.connect(server)
        reader._transport.pause_reading()
        await asyncio.wait_for(finished.wait(), 3)
        self.assertTrue(observed)
        self.assertLessEqual(max(observed), 8192)
        server.shutdown()
        await task
        self.assertEqual(server.status.connections, 0)

    async def test_shutdown_closes_idle_connections_and_cancels_active_once(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def app(scope, receive, send):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        server, task = await self.start(app)
        idle, _ = await self.connect(server, b"")
        active, _ = await self.connect(server)
        await entered.wait()
        server.shutdown()
        server.shutdown()
        await asyncio.wait_for(task, 0.5)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(await idle.read(), b"")
        self.assertEqual(await active.read(), b"")
        self.assertFalse(server._tasks)

    async def test_drain_emits_connection_close_before_first_response_byte(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def app(scope, receive, send):
            entered.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"done"})
        server, task = await self.start(app, timeout_shutdown=1)
        reader, _ = await self.connect(server, b"GET / HTTP/1.1\r\nHost: a\r\n\r\n")
        await entered.wait()
        server.shutdown()
        release.set()
        response = await reader.read()
        self.assertIn(b"connection: close", response)
        self.assertTrue(response.endswith(b"done"))
        await task

    async def test_interim_response_has_write_deadline(self):
        class BlockedWriter:
            def write(self, data):
                pass
            async def drain(self):
                await asyncio.Event().wait()
        body = Body(None, BlockedWriter(), Config(timeout_write=0.01), 1, False, True)
        with self.assertRaises(ClientDisconnected):
            await asyncio.wait_for(body.receive(), 0.5)

    async def test_websocket_close_does_not_extend_global_drain_deadline(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "websocket.accept"})
            while (await receive())["type"] != "websocket.disconnect":
                pass
        server, task = await self.start(app, timeout_ws_close=5)
        reader, _ = await self.connect(server, b"GET / HTTP/1.1\r\nHost: a\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
        self.assertTrue((await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 101"))
        server.shutdown()
        self.assertTrue((await reader.readexactly(4)).startswith(b"\x88"))
        await asyncio.wait_for(task, 0.5)
        self.assertEqual(server.status.requests, 0)
        self.assertFalse(server._tasks)

    async def test_observer_failures_do_not_change_response(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body"})
        def observer(event):
            raise RuntimeError("private credentials")
        with self.assertLogs("serve_asgi.server", level="ERROR") as records:
            server, task = await self.start(app, observer=observer)
            reader, _ = await self.connect(server)
            self.assertTrue((await reader.read()).startswith(b"HTTP/1.1 200"))
            server.shutdown()
            await task
        self.assertNotIn("private credentials", repr(records.output))

    async def test_validate_new_budgets(self):
        for field, value in (("limit_requests", False), ("read_buffer_bytes", 1), ("write_buffer_bytes", 0), ("timeout_body", float("nan"))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                Config(**{field: value})
