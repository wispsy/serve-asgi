"""ASGI 3 callable contracts; application policy belongs to the caller."""

from collections.abc import Awaitable, Callable
from typing import Any

type Scope = dict[str, Any]
type Event = dict[str, Any]
type Receive = Callable[[], Awaitable[Event]]
type Send = Callable[[Event], Awaitable[None]]
type ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
