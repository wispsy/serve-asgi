"""Immutable serving snapshots and redacted synchronous event hooks."""

from dataclasses import dataclass
import json
import logging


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


class JsonFormatter(logging.Formatter):
    """Format only serving fields; never serialize arbitrary record attributes."""

    def format(self, record):
        data = {"level": record.levelname, "event": record.getMessage()}
        for name in ("connection_id", "request_id", "connections", "requests"):
            if hasattr(record, name):
                data[name] = getattr(record, name)
        return json.dumps(data, separators=(",", ":"))
