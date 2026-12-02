"""Immutable serving snapshots and redacted synchronous event hooks."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ServerStatus:
    live: bool
    ready: bool
    draining: bool
    connections: int
    requests: int
    accepted: int
    rejected: int
    completed: int


@dataclass(frozen=True, slots=True)
class ServerEvent:
    name: str
    connection_id: str | None
    request_id: str | None
    status: ServerStatus
