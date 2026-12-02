"""Bounded HTTP/1.1 framing, independent of application policy and listeners."""

import asyncio
from email.utils import formatdate
from http import HTTPStatus
import re
from urllib.parse import unquote_to_bytes, urlsplit

from .config import Config

TOKEN = rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_TOKEN = re.compile(TOKEN)
_EXTENSIONS = re.compile(rb'(?:[ \t]*;[ \t]*' + TOKEN + rb'(?:[ \t]*=[ \t]*(?:' + TOKEN + rb'|"(?:[\t !#-\[\]-~\x80-\xff]|\\[\t -~\x80-\xff])*"))?)*[ \t]*')
FORBIDDEN_TRAILERS = {b"host", b"content-length", b"transfer-encoding", b"connection", b"trailer", b"expect", b"upgrade", b"authorization", b"cookie", b"set-cookie"}


class HTTPError(ValueError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(str(status))


class ClientDisconnected(OSError):
    """The transport or completed response can no longer accept application output."""


class Input(asyncio.StreamReader):
    """Observe EOF without consuming a subsequent pipelined request."""

    def __init__(self, limit):
        super().__init__(limit=limit)
        self.disconnected = asyncio.Event()

    def feed_eof(self):
        self.disconnected.set()
        super().feed_eof()

    def set_exception(self, exc):
        self.disconnected.set()
        super().set_exception(exc)


def headers(lines):
    result = []
    for line in lines:
        name, separator, value = line.partition(b":")
        if not separator or not _TOKEN.fullmatch(name):
            raise HTTPError(400)
        value = value.strip(b" \t")
        if any(c < 32 and c != 9 or c == 127 for c in value):
            raise HTTPError(400)
        result.append((name.lower(), value))
    return result


def tokens(values):
    result = []
    for value in values:
        for token in value.split(b","):
            token = token.strip().lower()
            if not _TOKEN.fullmatch(token):
                raise HTTPError(400)
            result.append(token)
    return result


def authority(value):
    if not value or any(c <= 32 or c >= 127 or c in b"/@\\,?#" for c in value):
        raise HTTPError(400)
    try:
        parsed = urlsplit("//" + value.decode("ascii"))
        if not parsed.hostname:
            raise ValueError("empty host")
        parsed.port
    except ValueError as exc:
        raise HTTPError(400) from exc


def parse_request(head, config):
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
    if b"#" in target or any(c < 33 or c > 126 for c in target) or re.search(rb"%(?![0-9a-fA-F]{2})", target):
        raise HTTPError(400)
    fields = headers(lines[1:])
    hosts = [v for k, v in fields if k == b"host"]
    if len(hosts) != 1:
        raise HTTPError(400)
    authority(hosts[0])
    if target == b"*" and method == b"OPTIONS":
        path, query = b"*", b""
    elif target.startswith(b"/"):
        path, _, query = target.partition(b"?")
    else:
        try:
            parsed = urlsplit(target)
            if parsed.scheme not in (b"http", b"https") or not parsed.netloc:
                raise HTTPError(400)
            authority(parsed.netloc)
        except ValueError as exc:
            raise HTTPError(400) from exc
        fields = [(k, parsed.netloc if k == b"host" else v) for k, v in fields]
        path, query = parsed.path or b"/", parsed.query
    lengths = [v for k, v in fields if k == b"content-length"]
    if len(lengths) > 1 or lengths and (not lengths[0] or any(c not in b"0123456789" for c in lengths[0])):
        raise HTTPError(400)
    transfer = tokens([v for k, v in fields if k == b"transfer-encoding"])
    if transfer and lengths:
        raise HTTPError(400)
    if transfer and (transfer[-1] != b"chunked" or transfer.count(b"chunked") != 1):
        raise HTTPError(400)
    if transfer and transfer != [b"chunked"]:
        raise HTTPError(501)
    if lengths and len(lengths[0]) > 20:
        raise HTTPError(413)
    length = int(lengths[0]) if lengths else 0
    if length > config.max_body_bytes:
        raise HTTPError(413)
    expect = [v.lower() for k, v in fields if k == b"expect"]
    if expect and expect != [b"100-continue"]:
        raise HTTPError(417)
    connection = tokens([v for k, v in fields if k == b"connection"])
    if any(t in connection for t in (b"content-length", b"transfer-encoding", b"host")):
        raise HTTPError(400)
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.5"},
             "http_version": "1.1", "method": method.decode("ascii"), "scheme": "http",
             "path": unquote_to_bytes(path).decode("utf-8", errors="replace"),
             "raw_path": path, "query_string": query, "root_path": "", "headers": fields}
    return scope, length, bool(transfer), bool(expect), b"close" in connection


class Body:
    def __init__(self, reader, writer, config, length, chunked, expect):
        self.reader, self.writer, self.config = reader, writer, config
        self.remaining, self.chunked, self.expect = length, chunked, expect
        self.done = not chunked and length == 0
        self.continued = False
        self.response_started = False
        self.delivered = False
        self.notified_disconnect = False
        self.response_done = asyncio.Event()
        self.deadline = asyncio.get_running_loop().time() + config.timeout_body
        self.total = self.chunk_remaining = self.extension_bytes = 0
        self.trailers = []
        self.failed = False
        self._lock = asyncio.Lock()

    async def _read(self, count=None):
        try:
            async with asyncio.timeout_at(self.deadline):
                if count is not None:
                    return await self.reader.readexactly(count)
                return await self.reader.readuntil(b"\r\n")
        except TimeoutError as exc:
            raise HTTPError(408) from exc
        except (asyncio.LimitOverrunError, asyncio.IncompleteReadError) as exc:
            raise HTTPError(400) from exc
        except ConnectionError as exc:
            raise ClientDisconnected("client disconnected while reading request body") from exc

    async def _chunk(self):
        if self.done:
            return b""
        if self.expect and not self.continued and not self.response_started:
            try:
                async with asyncio.timeout(self.config.timeout_write):
                    self.writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                    await self.writer.drain()
            except (OSError, TimeoutError) as exc:
                raise ClientDisconnected("client cannot accept interim response") from exc
            self.continued = True
        if not self.chunked:
            data = await self._read(min(self.remaining, self.config.max_chunk_bytes))
            self.remaining -= len(data)
            self.done = self.remaining == 0
            return data
        if self.chunk_remaining == 0:
            line = await self._read()
            if len(line) > self.config.max_header_bytes:
                raise HTTPError(431)
            size, separator, extensions = line[:-2].partition(b";")
            if separator:
                size = size.rstrip(b" \t")
            if not re.fullmatch(rb"[0-9a-fA-F]{1,16}", size):
                raise HTTPError(400)
            if separator:
                extensions = b";" + extensions
                self.extension_bytes += len(extensions)
                if not _EXTENSIONS.fullmatch(extensions):
                    raise HTTPError(400)
                if self.extension_bytes > self.config.max_header_bytes:
                    raise HTTPError(431)
            self.chunk_remaining = int(size, 16)
            if self.total + self.chunk_remaining > self.config.max_body_bytes:
                raise HTTPError(413)
            if self.chunk_remaining == 0:
                lines, total = [], 0
                while True:
                    line = await self._read()
                    total += len(line)
                    if total > self.config.max_trailer_bytes:
                        raise HTTPError(431)
                    if line == b"\r\n":
                        break
                    lines.append(line[:-2])
                self.trailers = headers(lines)
                if any(k in FORBIDDEN_TRAILERS for k, _ in self.trailers):
                    raise HTTPError(400)
                self.done = True
                return b""
        data = await self._read(min(self.chunk_remaining, self.config.max_chunk_bytes))
        self.chunk_remaining -= len(data)
        self.total += len(data)
        if self.chunk_remaining == 0 and await self._read(2) != b"\r\n":
            raise HTTPError(400)
        return data

    async def receive(self):
        async with self._lock:
            if self.response_done.is_set():
                self.notified_disconnect = True
                return {"type": "http.disconnect"}
            if not self.delivered or not self.done:
                try:
                    data = await self._chunk()
                except (HTTPError, ClientDisconnected):
                    self.failed = True
                    raise
                self.delivered = True
                return {"type": "http.request", "body": data, "more_body": not self.done}
            disconnected = asyncio.create_task(self.reader.disconnected.wait())
            completed = asyncio.create_task(self.response_done.wait())
            try:
                await asyncio.wait((disconnected, completed), return_when=asyncio.FIRST_COMPLETED)
                self.notified_disconnect = True
                return {"type": "http.disconnect"}
            finally:
                disconnected.cancel()
                completed.cancel()
                await asyncio.gather(disconnected, completed, return_exceptions=True)

    async def drain(self):
        while not self.done:
            await self._chunk()


def validate_response_headers(fields, limit, *, trailers=False):
    result, total = [], 0
    for name, value in fields:
        if not isinstance(name, bytes) or not isinstance(value, bytes) or not _TOKEN.fullmatch(name) or any(c < 32 and c != 9 or c == 127 for c in value):
            raise ValueError("invalid response header")
        name = name.lower()
        if trailers and name in FORBIDDEN_TRAILERS:
            raise ValueError("forbidden response trailer")
        total += len(name) + len(value) + 4
        if total > limit:
            raise ValueError("response headers exceed byte budget")
        result.append((name, value))
    return result, total


class Response:
    def __init__(self, writer, config, scope, body, close, stopped=None):
        self.writer, self.config, self.scope, self.body = writer, config, scope, body
        self.close = close
        self.stopped = stopped
        self.started = self.wire_started = self.complete = self.body_done = False
        self.status = self.sent = self.trailer_bytes = 0
        self.fields = []
        self.expected = None
        self.trailers = self.chunked = False
        self._lock = asyncio.Lock()

    async def _write(self, data):
        try:
            async with asyncio.timeout(self.config.timeout_write):
                for start in range(0, len(data), self.config.max_chunk_bytes):
                    self.writer.write(memoryview(data)[start:start + self.config.max_chunk_bytes])
                    await self.writer.drain()
        except (OSError, RuntimeError, TimeoutError) as exc:
            raise ClientDisconnected("client cannot accept response output") from exc

    @property
    def no_body(self):
        return self.scope["method"] == "HEAD" or self.status in (204, 205, 304)

    async def send(self, event):
        async with self._lock:
            if self.complete or self.writer.is_closing() or self.body.notified_disconnect:
                raise ClientDisconnected("response is complete or connection is closed")
            kind = event.get("type")
            if kind == "http.response.start" and not self.started:
                self.status = event["status"]
                if type(self.status) is not int or not 200 <= self.status <= 599:
                    raise ValueError("response status must be 200-599")
                self.trailers = event.get("trailers", False)
                fields, _ = validate_response_headers(event.get("headers", []), self.config.max_header_bytes)
                for name, value in fields:
                    if name == b"connection":
                        self.close |= b"close" in tokens([value])
                        continue
                    if name == b"transfer-encoding":
                        continue
                    if name == b"content-length":
                        if self.expected is not None or not re.fullmatch(rb"[0-9]{1,20}", value):
                            raise ValueError("invalid response content-length")
                        self.expected = int(value)
                        if self.status in (204, 205):
                            continue
                    self.fields.append((name, value))
                if self.trailers and (self.expected is not None or self.no_body):
                    raise ValueError("trailers require a body without content-length")
                self.started = True
                return
            if kind == "http.response.trailers" and self.body_done and self.trailers:
                fields, size = validate_response_headers(event.get("headers", []), self.config.max_trailer_bytes, trailers=True)
                self.trailer_bytes += size
                if self.trailer_bytes > self.config.max_trailer_bytes:
                    raise ValueError("response trailer budget exceeded")
                await self._write(b"".join(k + b": " + v + b"\r\n" for k, v in fields))
                if not event.get("more_trailers", False):
                    await self._write(b"\r\n")
                    self.complete = True
                    self.body.response_done.set()
                return
            if kind != "http.response.body" or not self.started or self.body_done:
                raise ValueError("unexpected ASGI response event")
            data = event.get("body", b"")
            if not isinstance(data, bytes):
                raise ValueError("response body must be bytes")
            if not self.no_body:
                self.sent += len(data)
                if self.expected is not None and (self.sent > self.expected or not event.get("more_body", False) and self.sent != self.expected):
                    raise ValueError("response body does not match content-length")
            if not self.wire_started:
                self.close |= self.body.failed or self.body.expect and not self.body.continued and not self.body.done
                self.close |= self.stopped is not None and self.stopped.is_set()
                self.chunked = not self.no_body and self.expected is None and (not self.close or self.trailers)
                fields = list(self.fields)
                if not any(k == b"date" for k, _ in fields):
                    fields.append((b"date", formatdate(usegmt=True).encode("ascii")))
                if self.chunked:
                    fields.append((b"transfer-encoding", b"chunked"))
                if self.close:
                    fields.append((b"connection", b"close"))
                if self.status == 205:
                    fields.append((b"content-length", b"0"))
                phrase = HTTPStatus(self.status).phrase if self.status in HTTPStatus else ""
                self.wire_started = True
                self.body.response_started = True
                await self._write(f"HTTP/1.1 {self.status} {phrase}\r\n".encode("ascii") + b"".join(k + b": " + v + b"\r\n" for k, v in fields) + b"\r\n")
            if not self.no_body:
                for offset in range(0, len(data), self.config.max_chunk_bytes):
                    chunk = memoryview(data)[offset:offset + self.config.max_chunk_bytes]
                    if self.chunked:
                        await self._write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    else:
                        await self._write(chunk)
            if not event.get("more_body", False):
                self.body_done = True
                if self.chunked:
                    await self._write(b"0\r\n" + (b"" if self.trailers else b"\r\n"))
                if not self.trailers:
                    self.complete = True
                    self.body.response_done.set()
