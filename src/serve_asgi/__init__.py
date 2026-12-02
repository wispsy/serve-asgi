"""Composable ASGI application serving."""

from .config import Config
from .settings import Settings, load_settings
from .diagnostics import ServerEvent, ServerStatus
from .lifespan import Lifespan, LifespanError
from .loading import load_app
from .listeners import Listener
from .server import ClientDisconnected, Server
from .types import ASGIApp, Receive, Scope, Send

__all__ = ["ASGIApp", "ClientDisconnected", "Config", "Lifespan", "LifespanError", "Listener", "Receive", "Scope", "Send", "Server", "load_app"]
__all__ += ["ServerEvent", "ServerStatus"]


def main() -> None:
    from .cli import main as cli

    cli()

__all__ += ["Settings", "load_settings"]
