"""ASGI execution with bounded HTTP/1.1 streaming and graceful draining."""

import asyncio
import contextlib
from http import HTTPStatus
import logging
import signal
import ssl
from uuid import uuid4

from .config import Config
from .diagnostics import ServerEvent, ServerStatus
from .lifespan import Lifespan
from .loading import load_app
from .listeners import Listener
from .proxy import apply_proxy
from .types import ASGIApp
from .http import Body, ClientDisconnected, HTTPError, Input, Response, parse_request, tokens
from .websocket import WebSocket

logger = logging.getLogger(__name__)


class Server:
    """Single-use TCP server with finite request and cooperative shutdown budgets."""

    def __init__(self, app: str | ASGIApp, config: Config | None = None, *, listener: Listener | None = None, ssl_context: ssl.SSLContext | None = None, observer=None) -> None:
        self.app = load_app(app)
        self.config = config or Config()
        if ssl_context is not None and (not isinstance(ssl_context, ssl.SSLContext) or ssl_context.protocol != ssl.PROTOCOL_TLS_SERVER):
            raise ValueError("ssl_context must be an SSLContext for TLS servers")
        self.listener, self.ssl_context = listener, ssl_context
        self.started = asyncio.Event()
        self.address: tuple | str | None = None
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._listener: asyncio.Server | None = None
        self._lifespan = Lifespan(self.app, self.config)
        self._used = False
        self._cleanup_listener = lambda: None
        self._writers = set()
        self._live = False
        self._requests = self._accepted = self._rejected = self._completed = 0
        self._observer = observer

    @property
    def status(self) -> ServerStatus:
        return ServerStatus(self._live, self.started.is_set() and not self._stop.is_set(),
                            self._live and self._stop.is_set(), len(self._writers), self._requests,
                            self._accepted, self._rejected, self._completed)

    def _emit(self, name, connection_id=None, request_id=None):
        event = ServerEvent(name, connection_id, request_id, self.status)
        logger.info(name, extra={"connection_id": connection_id, "request_id": request_id,
                                "connections": event.status.connections, "requests": event.status.requests})
        if self._observer is not None:
            try:
                self._observer(event)
            except Exception:
                logger.error("Serving observer failed")

    def shutdown(self) -> None:
        """Request a drain from the serving event loop."""
        self._stop.set()
        if self._listener is not None:
            self._listener.close()

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._stop.is_set() or len(self._tasks) >= self.config.limit_concurrency:
            self._rejected += 1
            writer.transport.abort()
            self._emit("connection.rejected")
            return
        writer.transport.set_write_buffer_limits(high=self.config.write_buffer_bytes, low=self.config.write_buffer_bytes // 2)
        self._writers.add(writer)
        self._accepted += 1
        task = asyncio.create_task(self._handle(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def serve(self) -> None:
        if self._used:
            raise RuntimeError("Server instances can only serve once")
        self._used = True
        self._live = True
        try:
            await self._lifespan.start()
            loop = asyncio.get_running_loop()
            def protocol():
                reader = Input(self.config.read_buffer_bytes)
                return asyncio.StreamReaderProtocol(reader, self._accept, loop=loop)
            # Admission precedes TLS so unauthenticated handshakes consume the same budget.
            options = {}
            if self.listener is None:
                self._listener = await loop.create_server(
                    protocol, self.config.host, self.config.port, backlog=self.config.limit_concurrency, **options,
                )
            else:
                self._listener, self._cleanup_listener = await self.listener.start(loop, protocol, self.config, **options)
            self.address = self._listener.sockets[0].getsockname()
            self.started.set()
            self._emit("server.ready")
            await self._stop.wait()
        finally:
            self._stop.set()
            self._emit("server.draining")
            if self._listener is not None:
                self._listener.close()
            if self._tasks:
                _, pending = await asyncio.wait(self._tasks, timeout=self.config.timeout_shutdown)
                for task in pending:
                    task.cancel()
                if pending:
                    for writer in tuple(self._writers):
                        writer.transport.abort()
                await asyncio.gather(*pending, return_exceptions=True)
            if self._listener is not None:
                await self._listener.wait_closed()
            try:
                await self._lifespan.stop()
            finally:
                self._cleanup_listener()
                self._live = False
                self._emit("server.stopped")

    async def _error(self, writer: asyncio.StreamWriter, status: int) -> None:
        with contextlib.suppress(OSError, TimeoutError):
            async with asyncio.timeout(self.config.timeout_write):
                writer.write(f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\ncontent-length: 0\r\nconnection: close\r\n\r\n".encode("ascii"))
                await writer.drain()

    async def _head(self, reader, idle):
        read = asyncio.create_task(reader.readuntil(b"\r\n\r\n"))
        stopped = asyncio.create_task(self._stop.wait())
        try:
            async with asyncio.timeout(self.config.timeout_keep_alive if idle else self.config.timeout_request):
                done, _ = await asyncio.wait((read, stopped), return_when=asyncio.FIRST_COMPLETED)
                if stopped in done:
                    raise ClientDisconnected("server is draining")
                head = read.result()
            if len(head) > self.config.max_header_bytes:
                raise HTTPError(431)
            return head
        except asyncio.LimitOverrunError as exc:
            raise HTTPError(431) from exc
        except TimeoutError as exc:
            if idle:
                raise ClientDisconnected("keep-alive expired") from exc
            raise HTTPError(408) from exc
        except ConnectionError as exc:
            raise ClientDisconnected("client disconnected during headers") from exc
        finally:
            read.cancel()
            stopped.cancel()
            await asyncio.gather(read, stopped, return_exceptions=True)

    async def _handle(self, reader, writer):
        response = None
        connection_id = uuid4().hex
        request_id = None
        active = False
        self._emit("connection.opened", connection_id)
        try:
            if self.ssl_context is not None:
                try:
                    await writer.start_tls(self.ssl_context, ssl_handshake_timeout=self.config.timeout_tls_handshake,
                                           ssl_shutdown_timeout=self.config.timeout_tls_shutdown)
                    writer.transport.set_write_buffer_limits(high=self.config.write_buffer_bytes, low=self.config.write_buffer_bytes // 2)
                except (OSError, TimeoutError):
                    self._emit("tls.failed", connection_id)
                    return
            for number in range(self.config.max_requests):
                if active:
                    self._requests -= 1
                    self._completed += 1
                    self._emit("request.completed", connection_id, request_id)
                    active = False
                if self._stop.is_set():
                    break
                response = None
                try:
                    head = await self._head(reader, number > 0)
                except asyncio.IncompleteReadError as exc:
                    if exc.partial:
                        raise HTTPError(400) from exc
                    break
                scope, length, chunked, expect, close = parse_request(head, self.config)
                peer, local = writer.get_extra_info("peername"), writer.get_extra_info("sockname")
                scope.update(client=peer[:2] if isinstance(peer, tuple) else None,
                             server=local[:2] if isinstance(local, tuple) else None,
                             scheme="https" if writer.get_extra_info("ssl_object") is not None else "http",
                             state=self._lifespan.state.copy())
                apply_proxy(scope, self.config.trusted_proxies)
                if self._requests >= self.config.limit_requests:
                    self._rejected += 1
                    self._emit("request.rejected", connection_id)
                    raise HTTPError(503)
                request_id = uuid4().hex
                scope["extensions"] = {"serve_asgi.correlation": {"connection_id": connection_id, "request_id": request_id}}
                self._requests += 1
                active = True
                self._emit("request.started", connection_id, request_id)
                upgrades = [v.lower() for k, v in scope["headers"] if k == b"upgrade"]
                if upgrades:
                    if b"websocket" not in tokens(upgrades):
                        raise HTTPError(501)
                    if scope["method"] != "GET" or length or chunked or expect:
                        raise HTTPError(400)
                    await WebSocket(self.app, scope, reader, writer, self.config, self._stop).run()
                    break
                body = Body(reader, writer, self.config, length, chunked, expect)
                response = Response(writer, self.config, scope, body, close or number + 1 == self.config.max_requests, self._stop)
                deadline = asyncio.timeout(self.config.timeout_response)
                try:
                    async with deadline:
                        await self.app(scope, body.receive, response.send)
                except TimeoutError as exc:
                    if deadline.expired():
                        raise HTTPError(503) from exc
                    raise
                if not response.complete:
                    if body.notified_disconnect:
                        break
                    raise ValueError("application returned without completing its response")
                if response.close or body.failed or self._stop.is_set():
                    break
                await body.drain()
        except HTTPError as exc:
            if response is None or not response.wire_started:
                await self._error(writer, exc.status)
        except ClientDisconnected:
            pass
        except Exception:
            logger.error("ASGI request failed", extra={"connection_id": connection_id, "request_id": request_id})
            if response is None or not response.wire_started:
                await self._error(writer, 500)
        finally:
            if active:
                self._requests -= 1
                self._completed += 1
                self._emit("request.completed", connection_id, request_id)
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                async with asyncio.timeout(self.config.timeout_shutdown):
                    await writer.wait_closed()
            self._writers.discard(writer)
            self._emit("connection.closed", connection_id)

    def run(self) -> None:
        async def serve_with_signals() -> None:
            loop = asyncio.get_running_loop()
            previous = {}
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    old = signal.getsignal(sig)
                    loop.add_signal_handler(sig, self.shutdown)
                    previous[sig] = old
                except (NotImplementedError, ValueError):
                    pass
            try:
                await self.serve()
            finally:
                for sig, handler in previous.items():
                    loop.remove_signal_handler(sig)
                    signal.signal(sig, handler)

        asyncio.run(serve_with_signals())
