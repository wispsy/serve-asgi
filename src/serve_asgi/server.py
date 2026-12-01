"""A bounded development HTTP profile, not a complete HTTP/1.1 implementation."""

import asyncio
import contextlib
from email.utils import formatdate
from http import HTTPStatus
import logging
import re
import signal
from urllib.parse import unquote_to_bytes, urlsplit

from .config import Config
from .lifespan import Lifespan
from .loading import load_app
from .types import ASGIApp, Event

logger = logging.getLogger(__name__)
_TOKEN = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


class HTTPError(ValueError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(str(status))


class ClientDisconnected(OSError):
    """Sending cannot continue on a completed or closed connection."""


def _headers(lines: list[bytes]) -> list[tuple[bytes, bytes]]:
    headers = []
    for line in lines:
        name, separator, value = line.partition(b":")
        if not separator or not _TOKEN.fullmatch(name):
            raise HTTPError(400)
        value = value.strip(b" \t")
        if any(c < 32 and c != 9 or c == 127 for c in value):
            raise HTTPError(400)
        headers.append((name.lower(), value))
    return headers


def _request(head: bytes, config: Config) -> tuple[dict, int]:
    lines = head[:-4].split(b"\r\n")
    parts = lines[0].split(b" ")
    if len(parts) != 3:
        raise HTTPError(400)
    method, target, version = parts
    if not _TOKEN.fullmatch(method) or method != method.upper():
        raise HTTPError(400)
    if version != b"HTTP/1.1":
        raise HTTPError(505)
    if method == b"CONNECT":
        raise HTTPError(501)
    if not target.startswith(b"/") or b"#" in target or any(c < 33 or c > 126 for c in target) or re.search(rb"%(?![0-9a-fA-F]{2})", target):
        raise HTTPError(400)
    headers = _headers(lines[1:])
    hosts = [value for name, value in headers if name == b"host"]
    if len(hosts) != 1 or not hosts[0] or any(c <= 32 or c >= 127 or c in b"/@\\,?#" for c in hosts[0]):
        raise HTTPError(400)
    try:
        authority = urlsplit("//" + hosts[0].decode("ascii"))
        if not authority.hostname:
            raise ValueError("empty authority")
        authority.port
    except ValueError as exc:
        raise HTTPError(400) from exc
    lengths = [value for name, value in headers if name == b"content-length"]
    if len(lengths) > 1 or lengths and (not lengths[0] or any(c not in b"0123456789" for c in lengths[0])):
        raise HTTPError(400)
    names = {name for name, _ in headers}
    if b"transfer-encoding" in names:
        raise HTTPError(400 if lengths else 501)
    if b"expect" in names:
        raise HTTPError(417)
    if b"upgrade" in names:
        raise HTTPError(501)
    if lengths and len(lengths[0]) > 20:
        raise HTTPError(413)
    length = int(lengths[0]) if lengths else 0
    if length > config.max_body_bytes:
        raise HTTPError(413)
    raw_path, _, query = target.partition(b"?")
    return {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "method": method.decode("ascii"), "scheme": "http",
        "path": unquote_to_bytes(raw_path).decode("utf-8", errors="replace"),
        "raw_path": raw_path, "query_string": query, "root_path": "", "headers": headers,
    }, length


class Server:
    """Single-use TCP server with finite request and cooperative shutdown budgets."""

    def __init__(self, app: str | ASGIApp, config: Config | None = None) -> None:
        self.app = load_app(app)
        self.config = config or Config()
        self.started = asyncio.Event()
        self.address: tuple | None = None
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._listener: asyncio.Server | None = None
        self._lifespan = Lifespan(self.app, self.config)
        self._used = False

    def shutdown(self) -> None:
        """Request a drain from the serving event loop."""
        self._stop.set()

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._stop.is_set() or len(self._tasks) >= self.config.limit_concurrency:
            writer.close()
            return
        task = asyncio.create_task(self._handle(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def serve(self) -> None:
        if self._used:
            raise RuntimeError("Server instances can only serve once")
        self._used = True
        try:
            await self._lifespan.start()
            self._listener = await asyncio.start_server(
                self._accept, self.config.host, self.config.port,
                limit=self.config.max_header_bytes, backlog=self.config.limit_concurrency,
            )
            self.address = self._listener.sockets[0].getsockname()
            self.started.set()
            logger.info("Listening on %s", self.address)
            await self._stop.wait()
        finally:
            self._stop.set()
            if self._listener is not None:
                self._listener.close()
            if self._tasks:
                _, pending = await asyncio.wait(self._tasks, timeout=self.config.timeout_shutdown)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            if self._listener is not None:
                await self._listener.wait_closed()
            await self._lifespan.stop()

    async def _error(self, writer: asyncio.StreamWriter, status: int) -> None:
        with contextlib.suppress(OSError, TimeoutError):
            async with asyncio.timeout(self.config.timeout_shutdown):
                writer.write(f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\ncontent-length: 0\r\nconnection: close\r\n\r\n".encode("ascii"))
                await writer.drain()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        wire_started = False
        monitor = None
        try:
            async with asyncio.timeout(self.config.timeout_request):
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except asyncio.LimitOverrunError as exc:
                    raise HTTPError(431) from exc
                except ConnectionError as exc:
                    raise ClientDisconnected("client disconnected during request headers") from exc
                if len(head) > self.config.max_header_bytes:
                    raise HTTPError(431)
                scope, length = _request(head, self.config)
                try:
                    body = await reader.readexactly(length)
                except ConnectionError as exc:
                    raise ClientDisconnected("client disconnected during request body") from exc
                scope.update(client=writer.get_extra_info("peername")[:2], server=writer.get_extra_info("sockname")[:2], state=self._lifespan.state.copy())
                disconnected = asyncio.Event()

                async def watch_disconnect() -> None:
                    try:
                        while await reader.read(16_384):
                            pass  # This profile closes rather than processing another request.
                    except OSError:
                        pass
                    finally:
                        disconnected.set()

                monitor = asyncio.create_task(watch_disconnect())
                received = False
                started = False
                complete = False
                status = 0
                response_headers = []
                expected = None
                sent = 0

                async def receive() -> Event:
                    nonlocal received
                    if complete:
                        return {"type": "http.disconnect"}
                    if not received:
                        received = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    await disconnected.wait()
                    return {"type": "http.disconnect"}

                async def send(event: Event) -> None:
                    nonlocal started, complete, status, response_headers, expected, sent, wire_started
                    if complete or writer.is_closing():
                        raise ClientDisconnected("response is complete or connection is closed")
                    kind = event.get("type")
                    if kind == "http.response.start" and not started:
                        if event.get("trailers", False):
                            raise ValueError("response trailers are not supported by this profile")
                        status = event["status"]
                        if type(status) is not int or not 200 <= status <= 599:
                            raise ValueError("response status must be 200-599")
                        header_size = 0
                        for name, value in event.get("headers", []):
                            if not isinstance(name, bytes) or not isinstance(value, bytes) or not _TOKEN.fullmatch(name) or any(c < 32 and c != 9 or c == 127 for c in value):
                                raise ValueError("invalid response header")
                            header_size += len(name) + len(value) + 4
                            if header_size > self.config.max_header_bytes:
                                raise ValueError("response headers exceed byte budget")
                            name = name.lower()
                            if name in (b"connection", b"transfer-encoding"):
                                continue
                            if name == b"content-length":
                                if expected is not None or not value or len(value) > 20 or any(c not in b"0123456789" for c in value):
                                    raise ValueError("invalid response content-length")
                                expected = int(value)
                                if status in (204, 205):
                                    continue
                            response_headers.append((name, value))
                        started = True
                        return
                    if kind != "http.response.body" or not started:
                        raise ValueError("unexpected ASGI response event")
                    data = event.get("body", b"")
                    if not isinstance(data, bytes):
                        raise ValueError("response body must be bytes")
                    no_body = scope["method"] == "HEAD" or status in (204, 205, 304)
                    if not no_body:
                        sent += len(data)
                        if expected is not None and (sent > expected or not event.get("more_body", False) and sent != expected):
                            raise ValueError("response body does not match content-length")
                    if not wire_started:
                        phrase = HTTPStatus(status).phrase if status in HTTPStatus else ""
                        headers = list(response_headers)
                        if not any(name == b"date" for name, _ in headers):
                            headers.append((b"date", formatdate(usegmt=True).encode("ascii")))
                        headers.append((b"connection", b"close"))
                        if status == 205:
                            headers.append((b"content-length", b"0"))
                        writer.write(f"HTTP/1.1 {status} {phrase}\r\n".encode("ascii") + b"".join(name + b": " + value + b"\r\n" for name, value in headers) + b"\r\n")
                        wire_started = True
                    try:
                        if not no_body:
                            for offset in range(0, len(data), 65_536):
                                writer.write(memoryview(data)[offset:offset + 65_536])
                                await writer.drain()
                        await writer.drain()
                    except (OSError, RuntimeError) as exc:
                        raise ClientDisconnected("client connection is closed") from exc
                    if not event.get("more_body", False):
                        complete = True
                        disconnected.set()

                await self.app(scope, receive, send)
                if not complete:
                    raise ValueError("application returned without completing its response")
        except HTTPError as exc:
            if not wire_started:
                await self._error(writer, exc.status)
        except asyncio.IncompleteReadError:
            if not wire_started:
                await self._error(writer, 400)
        except TimeoutError:
            if not wire_started:
                await self._error(writer, 408)
        except ClientDisconnected:
            pass
        except Exception:
            logger.exception("ASGI request failed")
            if not wire_started:
                await self._error(writer, 500)
        finally:
            if monitor is not None:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                async with asyncio.timeout(self.config.timeout_shutdown):
                    await writer.wait_closed()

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
