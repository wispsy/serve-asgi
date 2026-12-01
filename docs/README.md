# ASGI foundation

This developer foundation provides ASGI 3 callable aliases, immutable finite server configuration, explicit application loading and lifespan 2.0 handling. HTTP execution arrives in ASGI-02; full HTTP/1.1 and WebSockets have separate gates. The package has no process supervision, routing, authentication or session policy.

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
