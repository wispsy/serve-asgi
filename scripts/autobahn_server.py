"""Loopback-only protocol echo target for the external conformance suite."""

from serve_asgi import Config, Server
from serve_asgi.demo import app

Server(app, Config(port=9001, max_ws_message_bytes=16_777_216, max_ws_queue=2)).run()
