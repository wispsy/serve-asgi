"""Explicit resource budgets for the initial server profile."""

import math
from ipaddress import ip_network
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8000
    limit_concurrency: int = 128
    limit_requests: int = 128
    read_buffer_bytes: int = 65_536
    write_buffer_bytes: int = 65_536
    max_header_bytes: int = 16_384
    max_body_bytes: int = 1_048_576
    max_chunk_bytes: int = 65_536
    max_trailer_bytes: int = 16_384
    max_requests: int = 100
    max_ws_message_bytes: int = 1_048_576
    max_ws_queue: int = 16
    timeout_request: float = 10.0
    timeout_body: float = 10.0
    timeout_keep_alive: float = 5.0
    timeout_write: float = 10.0
    timeout_response: float = 300.0
    timeout_ws_idle: float = 60.0
    timeout_ws_ping: float = 20.0
    timeout_ws_pong: float = 10.0
    timeout_ws_close: float = 1.0
    timeout_shutdown: float = 5.0
    timeout_lifespan: float = 5.0
    timeout_tls_handshake: float = 5.0
    timeout_tls_shutdown: float = 1.0
    trusted_proxies: tuple[str, ...] = ()
    lifespan: Literal["auto", "on", "off"] = "auto"

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host:
            raise ValueError("host must be a nonempty string")
        if type(self.port) is not int or not 0 <= self.port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        for name in ("limit_concurrency", "limit_requests", "read_buffer_bytes", "write_buffer_bytes", "max_header_bytes", "max_body_bytes", "max_chunk_bytes", "max_trailer_bytes", "max_requests", "max_ws_message_bytes", "max_ws_queue"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("timeout_request", "timeout_body", "timeout_shutdown", "timeout_lifespan", "timeout_keep_alive", "timeout_write", "timeout_response", "timeout_ws_idle", "timeout_ws_ping", "timeout_ws_pong", "timeout_ws_close", "timeout_tls_handshake", "timeout_tls_shutdown"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a finite positive number")
        if self.read_buffer_bytes < max(self.max_header_bytes, self.max_trailer_bytes):
            raise ValueError("read buffer must accommodate header and trailer limits")
        if self.lifespan not in ("auto", "on", "off"):
            raise ValueError("lifespan must be auto, on or off")
        if not isinstance(self.trusted_proxies, tuple):
            raise ValueError("trusted_proxies must be an immutable tuple")
        for network in self.trusted_proxies:
            if not isinstance(network, str):
                raise ValueError("trusted proxies must be IP addresses, CIDRs or unix")
            if network != "unix":
                try:
                    ip_network(network, strict=False)
                except ValueError:
                    raise ValueError("trusted proxies must be IP addresses, CIDRs or unix") from None
