# Resource budgets and graceful shutdown

All budgets use immutable `Config` values. Positive integer capacities and finite positive deadlines are required. The defaults are finite; size them for the workload before application qualification.

| Boundary | Default and behavior |
| --- | --- |
| Connections | `limit_concurrency=128`, including TLS handshakes and idle links; excess transports abort before application execution |
| Active requests | `limit_requests=128` across all connections; HTTP requests and entire WebSocket sessions count; excess receives HTTP 503 and closes |
| Read buffering | `read_buffer_bytes=65536`; asyncio pauses above twice this watermark, with up to one transport read of overshoot; must accommodate header/trailer limits |
| Write buffering | `write_buffer_bytes=65536`; high watermark with half-sized low watermark; writes use at most `max_chunk_bytes` plus bounded framing before drain |
| HTTP input | Header, chunk metadata, trailers and total body have independent byte caps; body delivery uses `max_chunk_bytes` |
| WebSocket input | `max_ws_message_bytes * max_ws_queue` bounds queued payloads; one assembled/in-progress message and transport buffers add overhead |
| HTTP deadlines | `timeout_request` bounds the complete header, `timeout_body` the complete body, `timeout_keep_alive` idle reuse, `timeout_write` each bounded output operation, `timeout_response` the application response |
| TLS/WebSocket deadlines | Handshake, shutdown, idle frame, ping/pong and close deadlines are independently finite |

The connection cap multiplies the finite per-connection buffers to bound server-owned aggregate buffering. OS socket/TLS buffers and one incoming transport chunk add platform overhead. These are protocol budgets, not an RSS limit on application code: apps own their response objects, database handles and other allocations. Streaming responses should supply bounded chunks. WebSocket slow consumers backpressure the bounded message pump; stalled reads/writes and shutdown remain timed. Sustained RSS/descriptor/throughput qualification is owned by ASGI-10.

## Drain lifecycle

Call `shutdown()` from the serving event loop. It immediately stops accepting and changes readiness to false. Idle headers/keep-alive waits wake and close. Active HTTP responses may finish within `timeout_shutdown`; if response headers have not yet been emitted they carry `Connection: close`. No subsequent request is dispatched. WebSockets start close code 1001 and receive at most the remaining global drain window, even if their own close timeout is larger. After the global deadline, remaining handlers are cancelled and their transports aborted. Application lifespan shutdown then has its separate `timeout_lifespan` budget.

Handlers must cooperate with cancellation. A process supervisor supplies hard termination for uncooperative application code. `serve()` cancellation uses the same cleanup path. The caller continues to own injected original descriptors; owned Unix paths are cleaned up by inode identity.

## Health, metrics and correlation

`server.status` returns an immutable `ServerStatus`: live, ready, draining, current connection/request counts and cumulative accepted/rejected/completed counts. Live covers serving startup through lifespan teardown; ready requires completed startup, an accepting listener and no shutdown request. These indicate server lifecycle, not application/database health. Expose health endpoints through the application using its own dependency checks.

Inject `observer=callback` to receive immutable `ServerEvent` values for ready/draining/stopped, accepted/rejected connections, TLS failures and request start/completion. Callbacks are synchronous, quick and nonblocking; use an independently bounded exporter for asynchronous delivery. Callback exceptions are isolated and logged without their exception text. Events and structured Python logging fields include generated connection/request IDs and counts, excluding request headers, targets, client credentials and payloads. Application exception logging remains the application's responsibility to sanitize.

Each request scope offers the optional `extensions["serve_asgi.correlation"]` dictionary containing those two IDs. They provide a hook for interoperable metrics/traces; installing an exporter is optional. Connections retain one ID across ordered HTTP requests, each with its own request ID. Completion counts include failed request attempts that reached dispatch; rejection counts include connection and request admission rejections.
