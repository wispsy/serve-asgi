# ASGI foundation

This developer foundation provides ASGI 3 callable aliases, immutable finite server configuration, explicit application loading, lifespan 2.0 handling and a streaming HTTP/1.1 core. WebSockets and production conformance have separate gates. The package has no process supervision, routing, authentication or session policy.

```python
import asyncio
from serve_asgi import Config, Lifespan, load_app

async def example():
    app = load_app("serve_asgi.demo:app")
    async with Lifespan(app, Config(lifespan="on")) as lifespan:
        print(lifespan.state)

asyncio.run(example())
```

`uv run serve-asgi --check-app serve_asgi.demo:app` validates an import. Application references use `module:callable` with optional dotted attributes. Factories are not called implicitly. Import failures remain visible.

Config defaults to loopback port 8000, 128 connections, 16 KiB headers, 1 MiB request body, a 10-second request deadline, 5-second shutdown deadline and 5-second lifespan deadline. Port zero requests an ephemeral listener. Timeouts must be finite and positive; byte/connection budgets must be positive integers. Lifespan has `auto`, `on` and `off` modes.

In auto mode an application that rejects lifespan before acknowledging startup is treated as unsupported, as specified by ASGI. An explicit startup.failed aborts startup in every enabled mode. Silent applications time out; invalid event order and shutdown failure raise LifespanError. Startup/shutdown run in one event loop with an explicit state dictionary. Lifespan instances are single-use. Application coroutines must cooperate with task cancellation; hard isolation requires a supervised process.

See [development and releases](development.md), the [implementation plan](../IMPLEMENTATION_PLAN.md), and the [ASGI lifespan specification](https://asgi.readthedocs.io/en/latest/specs/lifespan.html).

## Run the development server

```sh
uv run serve-asgi serve_asgi.demo:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/
```

```python
from serve_asgi import Config, Server

Server("serve_asgi.demo:app", Config(port=8000)).run()
```

`run()` handles SIGINT/SIGTERM where the event loop supports signal handlers and restores prior handlers on exit. Inside an existing event loop use `await server.serve()` in an owned task, wait for `server.started`, and call `server.shutdown()` in that loop to request draining. `started` indicates a bound/accepting listener, not application-level health. Port zero selects an ephemeral port exposed through `server.address`. Instances are single-use.

## Current HTTP behavior

HTTP/1.1 persistence, incremental/chunked bodies, expectations, trailers and streaming are described in [the HTTP guide](http.md). The original one-request foundation profile remains recorded in the initial qualification guide as historical evidence.

[WebSocket behavior and qualification](websocket.md) defines ASGI events, framing, close semantics and the optional external test profile.

[Listeners, TLS and proxy trust](listeners.md) covers injected Unix/inherited sockets, ownership and explicit reverse proxy trust.

[Resource budgets and graceful shutdown](operations.md) describes flow control, lifecycle health and redacted event hooks.

[Pretty Notebook staging qualification](prettynb-staging.md) records the pinned installed application, private ingress profile and retained server rollback.

[Protocol and security gates](security-qualification.md) describes frozen/seeded corpora, nginx/reference agreement and scheduled protocol evidence.

[Load and soak qualification](load.md) records workloads, measurement scope, resource gates and repeatable baselines.

[Configuration and operator guide](operator-guide.md) covers strict TOML/CLI precedence, redacted diagnostics, certificates, tuning and incident/upgrade exercises.

[Core compatibility and guarantees](stability.md) records the v1 API, supported protocol/platform matrix and stable qualification boundaries.
