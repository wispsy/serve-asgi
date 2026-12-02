import asyncio
import contextlib
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import unittest

from serve_asgi import Config, Listener, Server


class ListenerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="asgi-", dir="/tmp")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "app.sock"
        self.scopes = []

    async def app(self, scope, receive, send):
        self.scopes.append(scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close"})
        else:
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"ok"})

    async def start(self, *, listener=None, tls=None, **overrides):
        config = Config(**({"port": 0, "lifespan": "off", "timeout_shutdown": 0.1} | overrides))
        server = Server(self.app, config, listener=listener, ssl_context=tls)
        task = asyncio.create_task(server.serve())
        async def stop():
            server.shutdown()
            await asyncio.wait_for(task, 2)
        self.addAsyncCleanup(stop)
        await asyncio.wait_for(server.started.wait(), 2)
        return server, task

    async def request(self, server, headers=b"", *, tls=None):
        if isinstance(server.address, str):
            reader, writer = await asyncio.open_unix_connection(server.address)
        else:
            reader, writer = await asyncio.open_connection(*server.address[:2], ssl=tls)
        try:
            writer.write(b"GET / HTTP/1.1\r\nHost: example\r\nConnection: close\r\n" + headers + b"\r\n")
            await writer.drain()
            return await asyncio.wait_for(reader.read(), 2)
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_unix_permissions_scope_and_cleanup(self):
        server, task = await self.start(listener=Listener(path=self.path))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue((await self.request(server)).endswith(b"ok"))
        self.assertIsNone(self.scopes[-1]["client"])
        self.assertIsNone(self.scopes[-1]["server"])
        server.shutdown()
        await task
        self.assertFalse(self.path.exists())

    async def test_unix_never_removes_preexisting_or_replaced_path(self):
        self.path.write_text("keep")
        server = Server(self.app, Config(lifespan="off"), listener=Listener(path=self.path))
        with self.assertRaises(OSError):
            await server.serve()
        self.assertEqual(self.path.read_text(), "keep")
        self.path.unlink()
        server, task = await self.start(listener=Listener(path=self.path))
        self.path.unlink()
        self.path.write_text("replacement")
        server.shutdown()
        await task
        self.assertEqual(self.path.read_text(), "replacement")

    async def test_inherited_tcp_listener_retains_parent_ownership(self):
        with socket.socket() as parent:
            parent.bind(("127.0.0.1", 0))
            parent.listen()
            server, task = await self.start(listener=Listener(fd=parent.fileno()))
            self.assertTrue((await self.request(server)).endswith(b"ok"))
            server.shutdown()
            await task
            self.assertEqual(parent.getsockname(), server.address)
            self.assertGreaterEqual(parent.fileno(), 0)

    async def test_inherited_unix_listener_retains_path(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as parent:
            parent.bind(str(self.path))
            parent.listen()
            server, task = await self.start(listener=Listener(fd=parent.fileno()))
            self.assertTrue((await self.request(server)).endswith(b"ok"))
            server.shutdown()
            await task
            self.assertTrue(self.path.exists())

    async def test_subprocess_descriptor_handoff_without_runner_import(self):
        with socket.socket() as parent:
            parent.bind(("127.0.0.1", 0))
            parent.listen()
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "serve_asgi", "serve_asgi.demo:app", "--fd", str(parent.fileno()),
                pass_fds=(parent.fileno(),), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            try:
                reader, writer = await asyncio.open_connection(*parent.getsockname())
                writer.write(b"GET / HTTP/1.1\r\nHost: app\r\nConnection: close\r\n\r\n")
                await writer.drain()
                self.assertIn(b"Hello from serve-asgi!", await asyncio.wait_for(reader.read(), 3))
                writer.close()
                await writer.wait_closed()
                process.send_signal(signal.SIGTERM)
                await asyncio.wait_for(process.wait(), 3)
                self.assertEqual(process.returncode, 0, await process.stderr.read())
                self.assertGreaterEqual(parent.fileno(), 0)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()

    async def test_invalid_listener_descriptors_and_configuration(self):
        for args in ({}, {"fd": -1}, {"fd": True}, {"path": self.path, "fd": 3}, {"path": self.path, "mode": 0o1000}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Listener(**args)
        with socket.socket() as parent:
            server = Server(self.app, Config(lifespan="off"), listener=Listener(fd=parent.fileno()))
            with self.assertRaises(ValueError):
                await server.serve()
            self.assertGreaterEqual(parent.fileno(), 0)
        for proxies in (["127.0.0.1"], ("*",), (True,)):
            with self.assertRaises(ValueError):
                Config(trusted_proxies=proxies)

    async def test_proxy_spoofing_is_ignored_without_peer_trust(self):
        server, _ = await self.start()
        await self.request(server, b"X-Forwarded-For: 203.0.113.4\r\nX-Forwarded-Proto: https\r\n")
        self.assertEqual(self.scopes[-1]["client"][0], "127.0.0.1")
        self.assertEqual(self.scopes[-1]["scheme"], "http")

    async def test_trusted_chain_stops_at_first_untrusted_hop(self):
        server, _ = await self.start(trusted_proxies=("127.0.0.0/8", "10.0.0.0/8"))
        response = await self.request(server, b"X-Forwarded-For: 198.51.100.1, 2001:db8::1, 10.0.0.2\r\nX-Forwarded-Proto: https\r\n")
        self.assertTrue(response.startswith(b"HTTP/1.1 200"))
        self.assertEqual(self.scopes[-1]["client"], ("2001:db8::1", 0))
        self.assertEqual(self.scopes[-1]["scheme"], "https")
        for fields in (b"X-Forwarded-For: invalid\r\n", b"X-Forwarded-Proto: ftp\r\n", b"X-Forwarded-For: 1.2.3.4\r\nX-Forwarded-For: 5.6.7.8\r\n"):
            self.assertTrue((await self.request(server, fields)).startswith(b"HTTP/1.1 400"))

    async def test_unix_proxy_requires_explicit_trust(self):
        server, _ = await self.start(listener=Listener(path=self.path), trusted_proxies=("unix",))
        await self.request(server, b"X-Forwarded-For: 203.0.113.4\r\nX-Forwarded-Proto: https\r\n")
        self.assertEqual(self.scopes[-1]["client"], ("203.0.113.4", 0))

    async def test_tls_verification_failure_and_handshake_timeout(self):
        cert, key = Path(self.directory.name) / "cert.pem", Path(self.directory.name) / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()
        failures = []
        loop.set_exception_handler(lambda loop, context: failures.append(context))
        self.addCleanup(loop.set_exception_handler, previous)
        server, _ = await self.start(tls=tls, timeout_tls_handshake=0.05)
        client = ssl.create_default_context(cafile=str(cert))
        self.assertTrue((await self.request(server, tls=client)).endswith(b"ok"))
        self.assertEqual(self.scopes[-1]["scheme"], "https")
        with self.assertRaises(ssl.SSLCertVerificationError):
            await asyncio.open_connection(*server.address[:2], ssl=ssl.create_default_context())
        reader, writer = await asyncio.open_connection(*server.address[:2])
        self.assertEqual(await asyncio.wait_for(reader.read(), 1), b"")
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        self.assertEqual(len(self.scopes), 1)
        await asyncio.wait_for(asyncio.gather(*tuple(server._tasks)), 0.5)
        self.assertEqual(server.status.connections, 0)

