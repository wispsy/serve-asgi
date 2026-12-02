"""RFC 6455 framing and ASGI 2.5 events; messaging policy belongs to applications."""

import asyncio
import base64
import codecs
import hashlib
import logging
import secrets
import struct

from .http import ClientDisconnected, HTTPError, TOKEN, tokens, validate_response_headers
import re

logger = logging.getLogger(__name__)
_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class ProtocolError(Exception):
    def __init__(self, code=1002):
        self.code = code


def valid_close(code):
    return type(code) is int and (1000 <= code <= 1014 and code not in (1004, 1005, 1006) or 3000 <= code <= 4999)


class WebSocket:
    def __init__(self, app, scope, reader, writer, config, stopped):
        self.app, self.reader, self.writer, self.config, self.stopped = app, reader, writer, config, stopped
        self.scope = scope | {"type": "websocket", "scheme": "wss" if scope["scheme"] == "https" else "ws"}
        self.scope.pop("method", None)
        self.queue = asyncio.Queue(maxsize=config.max_ws_queue)
        self.accepted, self.closed = asyncio.Event(), asyncio.Event()
        self.code, self.reason = 1006, ""
        self.denied = self.sent_close = self.connected_event = False
        self.pump = None
        self._write_lock, self._send_lock = asyncio.Lock(), asyncio.Lock()
        self._pong = asyncio.Event()
        self._ping = None

    def validate(self):
        fields = self.scope["headers"]
        values = lambda name: [v for k, v in fields if k == name]
        if self.scope.get("http_version") != "1.1" or b"upgrade" not in tokens(values(b"connection")) or b"websocket" not in tokens(values(b"upgrade")):
            raise HTTPError(400)
        keys = values(b"sec-websocket-key")
        try:
            if len(keys) != 1 or len(base64.b64decode(keys[0], validate=True)) != 16:
                raise ValueError
        except ValueError as exc:
            raise HTTPError(400) from exc
        self.key = keys[0]
        protocols = []
        for field in values(b"sec-websocket-protocol"):
            for item in field.split(b","):
                item = item.strip()
                if not re.fullmatch(TOKEN, item) or item.decode("ascii") in protocols:
                    raise HTTPError(400)
                protocols.append(item.decode("ascii"))
        self.scope["subprotocols"] = protocols
        return values(b"sec-websocket-version") == [b"13"]

    async def deny(self, status):
        extra = b"sec-websocket-version: 13\r\n" if status == 426 else b""
        self.writer.write(f"HTTP/1.1 {status} Denied\r\nconnection: close\r\ncontent-length: 0\r\n".encode() + extra + b"\r\n")
        async with asyncio.timeout(self.config.timeout_write):
            await self.writer.drain()
        self.denied = True
        self.closed.set()

    async def frame(self, opcode, data=b"", *, final=True):
        async with self._write_lock:
            length = len(data)
            header = bytes([(0x80 if final else 0) | opcode])
            if length < 126:
                header += bytes([length])
            elif length <= 65535:
                header += b"\x7e" + struct.pack("!H", length)
            else:
                header += b"\x7f" + struct.pack("!Q", length)
            try:
                async with asyncio.timeout(self.config.timeout_write):
                    self.writer.write(header)
                    for offset in range(0, length, self.config.max_chunk_bytes):
                        self.writer.write(memoryview(data)[offset:offset + self.config.max_chunk_bytes])
                        await self.writer.drain()
                    await self.writer.drain()
            except (OSError, RuntimeError, TimeoutError) as exc:
                raise ClientDisconnected("WebSocket transport is closed") from exc

    async def read_frame(self, message_opcode=None, decoder=None, message_size=0):
        async with asyncio.timeout(self.config.timeout_ws_idle):
            first, second = await self.reader.readexactly(2)
            final, opcode = bool(first & 0x80), first & 15
            length = second & 127
            if first & 0x70 or not second & 0x80 or opcode not in (0, 1, 2, 8, 9, 10):
                raise ProtocolError()
            if opcode >= 8 and (not final or length > 125):
                raise ProtocolError()
            if length == 126:
                length = struct.unpack("!H", await self.reader.readexactly(2))[0]
                if length < 126:
                    raise ProtocolError()
            elif length == 127:
                length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
                if length < 65536 or length >> 63:
                    raise ProtocolError()
            if length > self.config.max_ws_message_bytes:
                raise ProtocolError(1009)
            data_frame = opcode < 8 and not self.sent_close
            if data_frame:
                if opcode == 0 and message_opcode is None or opcode in (1, 2) and message_opcode is not None:
                    raise ProtocolError()
                if message_size + length > self.config.max_ws_message_bytes:
                    raise ProtocolError(1009)
                if opcode in (1, 2):
                    decoder = codecs.getincrementaldecoder("utf-8")() if opcode == 1 else None
            mask = await self.reader.readexactly(4)
            payload = bytearray()
            while len(payload) < length:
                wire = await self.reader.read(min(length - len(payload), self.config.max_chunk_bytes))
                if not wire:
                    raise asyncio.IncompleteReadError(bytes(payload), length)
                offset = len(payload)
                piece = bytes(byte ^ mask[(offset + index) % 4] for index, byte in enumerate(wire))
                if data_frame and decoder is not None:
                    try:
                        decoder.decode(piece, final=final and offset + len(piece) == length)
                    except UnicodeDecodeError as exc:
                        raise ProtocolError(1007) from exc
                payload.extend(piece)
            if data_frame and decoder is not None and length == 0:
                try:
                    decoder.decode(b"", final=final)
                except UnicodeDecodeError as exc:
                    raise ProtocolError(1007) from exc
            return final, opcode, bytes(payload), decoder

    async def read_messages(self):
        message = bytearray()
        message_opcode = decoder = None
        try:
            while True:
                final, opcode, payload, decoder = await self.read_frame(message_opcode, decoder, len(message))
                if opcode == 8:
                    if len(payload) == 1:
                        raise ProtocolError()
                    code, reason = 1005, ""
                    if payload:
                        code = struct.unpack("!H", payload[:2])[0]
                        if not valid_close(code):
                            raise ProtocolError()
                        try:
                            reason = payload[2:].decode("utf-8")
                        except UnicodeDecodeError as exc:
                            raise ProtocolError(1007) from exc
                    self.code, self.reason = code, reason
                    if not self.sent_close:
                        self.sent_close = True
                        await self.frame(8, payload)
                    return
                if opcode == 9:
                    await self.frame(10, payload)
                    continue
                if opcode == 10:
                    if payload == self._ping:
                        self._pong.set()
                    continue
                if self.sent_close:
                    continue
                if opcode == 0:
                    if message_opcode is None:
                        raise ProtocolError()
                else:
                    if message_opcode is not None:
                        raise ProtocolError()
                    message_opcode = opcode
                if len(message) + len(payload) > self.config.max_ws_message_bytes:
                    raise ProtocolError(1009)
                message.extend(payload)
                if final:
                    event = {"type": "websocket.receive"}
                    event["text" if message_opcode == 1 else "bytes"] = message.decode("utf-8") if message_opcode == 1 else bytes(message)
                    await self.queue.put(event)
                    message = bytearray()
                    message_opcode = decoder = None
        except ProtocolError as exc:
            self.code, self.reason = exc.code, ""
            if not self.sent_close:
                self.sent_close = True
                try:
                    await self.frame(8, struct.pack("!H", exc.code))
                except ClientDisconnected:
                    pass
        except (asyncio.IncompleteReadError, ConnectionError, ClientDisconnected, TimeoutError):
            self.code, self.reason = 1006, ""
        finally:
            self.closed.set()

    async def receive(self):
        if not self.connected_event:
            self.connected_event = True
            return {"type": "websocket.connect"}
        if self.closed.is_set():
            return {"type": "websocket.disconnect", "code": self.code, "reason": self.reason}
        if not self.accepted.is_set():
            raise ValueError("accept or close WebSocket before receiving messages")
        message = asyncio.create_task(self.queue.get())
        closed = asyncio.create_task(self.closed.wait())
        try:
            await asyncio.wait((message, closed), return_when=asyncio.FIRST_COMPLETED)
            if self.closed.is_set():
                return {"type": "websocket.disconnect", "code": self.code, "reason": self.reason}
            return message.result()
        finally:
            message.cancel()
            closed.cancel()
            await asyncio.gather(message, closed, return_exceptions=True)

    async def close(self, code=1000, reason=""):
        if not valid_close(code) or not isinstance(reason, str):
            raise ValueError("invalid WebSocket close code or reason")
        payload = struct.pack("!H", code) + reason.encode("utf-8")
        if len(payload) > 125:
            raise ValueError("WebSocket close reason exceeds control-frame budget")
        try:
            async with asyncio.timeout(self.config.timeout_ws_close):
                if not self.sent_close:
                    self.sent_close = True
                    await self.frame(8, payload)
                await self.closed.wait()
        except (TimeoutError, ClientDisconnected):
            self.closed.set()

    async def send(self, event):
        async with self._send_lock:
            kind = event.get("type")
            if self.closed.is_set() or self.writer.is_closing():
                raise ClientDisconnected("WebSocket is closed")
            if kind == "websocket.accept" and not self.accepted.is_set():
                protocol = event.get("subprotocol")
                if protocol is not None and protocol not in self.scope["subprotocols"]:
                    raise ValueError("selected WebSocket subprotocol was not offered")
                fields, _ = validate_response_headers(event.get("headers", []), self.config.max_header_bytes)
                if any(k in (b"upgrade", b"connection", b"sec-websocket-accept", b"sec-websocket-protocol", b"sec-websocket-extensions") for k, _ in fields):
                    raise ValueError("WebSocket handshake headers belong to the server")
                accept = base64.b64encode(hashlib.sha1(self.key + _GUID, usedforsecurity=False).digest())
                output = b"HTTP/1.1 101 Switching Protocols\r\nupgrade: websocket\r\nconnection: Upgrade\r\nsec-websocket-accept: " + accept + b"\r\n"
                if protocol is not None:
                    output += b"sec-websocket-protocol: " + protocol.encode("ascii") + b"\r\n"
                output += b"".join(k + b": " + v + b"\r\n" for k, v in fields) + b"\r\n"
                self.writer.write(output)
                async with asyncio.timeout(self.config.timeout_write):
                    await self.writer.drain()
                self.pump = asyncio.create_task(self.read_messages())
                self.accepted.set()
                return
            if kind == "websocket.close":
                if not self.accepted.is_set():
                    await self.deny(403)
                else:
                    await self.close(event.get("code", 1000), event.get("reason", ""))
                return
            if kind != "websocket.send" or not self.accepted.is_set():
                raise ValueError("unexpected ASGI WebSocket event")
            if self.sent_close:
                raise ClientDisconnected("WebSocket close handshake has started")
            text, binary = event.get("text"), event.get("bytes")
            if (text is None) == (binary is None) or text is not None and not isinstance(text, str) or binary is not None and not isinstance(binary, bytes):
                raise ValueError("exactly one text or bytes payload is required")
            payload = text.encode("utf-8") if text is not None else binary
            if len(payload) > self.config.max_ws_message_bytes:
                raise ValueError("WebSocket message exceeds byte budget")
            opcode = 1 if text is not None else 2
            if not payload:
                await self.frame(opcode)
            for offset in range(0, len(payload), self.config.max_chunk_bytes):
                chunk = memoryview(payload)[offset:offset + self.config.max_chunk_bytes]
                await self.frame(opcode if offset == 0 else 0, chunk, final=offset + len(chunk) == len(payload))

    async def heartbeat(self):
        while not self.closed.is_set():
            await asyncio.sleep(self.config.timeout_ws_ping)
            if self.closed.is_set() or self.sent_close:
                return
            self._ping = secrets.token_bytes(8)
            self._pong.clear()
            await self.frame(9, self._ping)
            try:
                await asyncio.wait_for(self._pong.wait(), self.config.timeout_ws_pong)
            except TimeoutError:
                await self.close(1001, "heartbeat expired")
                return

    async def run(self):
        if not self.validate():
            await self.deny(426)
            return
        application = asyncio.create_task(self.app(self.scope, self.receive, self.send))
        accepted = asyncio.create_task(self.accepted.wait())
        closed = asyncio.create_task(self.closed.wait())
        stopped = asyncio.create_task(self.stopped.wait())
        heartbeat = None
        try:
            async with asyncio.timeout(self.config.timeout_request):
                await asyncio.wait((application, accepted, closed, stopped), return_when=asyncio.FIRST_COMPLETED)
            if not self.accepted.is_set():
                if application.done():
                    await application
                if not self.denied:
                    await self.deny(503 if self.stopped.is_set() else 403)
                return
            heartbeat = asyncio.create_task(self.heartbeat())
            await asyncio.wait((application, self.pump, stopped, heartbeat), return_when=asyncio.FIRST_COMPLETED)
            if application.done():
                try:
                    await application
                except ClientDisconnected:
                    pass
                except Exception:
                    logger.exception("ASGI WebSocket application failed")
                    await self.close(1011, "application failed")
            if not self.closed.is_set():
                await self.close(1001 if self.stopped.is_set() else 1000, "server shutdown" if self.stopped.is_set() else "")
            if not application.done():
                await asyncio.wait((application,), timeout=self.config.timeout_shutdown)
        except asyncio.CancelledError:
            if self.accepted.is_set() and not self.closed.is_set():
                await self.close(1001, "server shutdown")
            raise
        finally:
            self.closed.set()
            tasks = [application, accepted, closed, stopped, self.pump, heartbeat]
            for task in tasks:
                if task is not None:
                    task.cancel()
            await asyncio.gather(*(t for t in tasks if t is not None), return_exceptions=True)
