# ASGI foundation

This developer foundation provides ASGI 3 callable aliases, immutable finite server configuration, explicit application loading, lifespan 2.0 handling and a bounded TCP HTTP profile. Full HTTP/1.1 and WebSockets have separate gates. The package has no process supervision, routing, authentication or session policy.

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

## Supported wire profile

| Area | Initial behavior |
| --- | --- |
| Requests | HTTP/1.1, uppercase method tokens, origin-form paths and one nonempty Host header |
| Request bodies | A single Content-Length; body fully read within the configured byte/deadline budgets before invoking the application |
| Responses | Ordered ASGI start/body events; chunked ASGI output streamed to a close-delimited HTTP response with drain-based flow control |
| Connections | One request per connection; Connection: close; excess concurrent connections close immediately |
| Metadata | Raw path, decoded UTF-8 path, raw query, duplicate ordered headers, client/server addresses and a shallow lifespan-state copy |
| Body rules | HEAD and 204/205/304 suppress payload; response Content-Length is validated where a body is sent |
| Failure | Malformed framing 400; oversized body 413; oversized headers 431; deadline before response 408; application error before body output 500 |
| Shutdown | Stop accepting, allow the configured drain interval, cancel cooperative request tasks, close connections, then run lifespan shutdown |

Transfer-Encoding requests, upgrades/WebSockets, CONNECT, HTTP/1.0, absolute/authority/asterisk targets, Expect, response trailers, TLS, Unix/inherited sockets and trusted proxy headers are outside this profile. Duplicate Content-Length is rejected even when equal; Transfer-Encoding with Content-Length is rejected before application execution. Pipelined bytes are discarded and the connection closes after the first response. App-supplied Transfer-Encoding and Connection headers are replaced by server framing.

The request timeout covers headers, body, application work and response writes; this development profile is unsuitable for long-lived SSE. Output is written in at most 64 KiB pieces with drain calls. The input body is bounded but buffered; incremental request streaming, keep-alive, chunk coding, file/SSE qualification, full conformance, security fuzzing and production exposure require the subsequent roadmap gates. Application coroutines must cooperate with cancellation. Serve behind the existing qualified stack until those gates pass.

[Initial developer qualification](qualification-v0.1.md) records the foundation release-review scope and reproduction commands.
