# WebSocket protocol and ASGI

The server implements RFC 6455 handshakes and base framing with ASGI HTTP/WebSocket message spec 2.5. HTTP, WebSocket and lifespan scopes share one event loop and shallow lifespan state copies. `serve_asgi.demo:app` provides a loopback echo example; real messaging, authentication and session policy belong to the application or serve-gateway.

The application receives websocket.connect, chooses websocket.accept (with an offered subprotocol and optional response headers) or websocket.close (HTTP 403 before acceptance), then consumes complete text/binary messages. Network fragments never reach application messages separately. Closing after acceptance initiates a bounded close handshake. Disconnect includes a close code and reason; sending after closure raises ClientDisconnected, an OSError subclass.

The server validates key/version/method/upgrade headers, enforces client masking and canonical lengths, handles interleaved control frames, incrementally validates UTF-8 and rejects invalid opcodes/reserved bits/close codes. Unknown protocol versions receive 426 with Sec-WebSocket-Version: 13. Optional compression/extensions and the HTTP denial-response extension are not advertised or negotiated. HTTP/2 extended CONNECT is outside this HTTP/1.1 server.

Per-connection defaults: 1 MiB messages, 16 queued messages, 64 KiB output fragments, 60-second read idle deadline, ping every 20 seconds with a 10-second pong budget and a 1-second close budget. These finite capacities are configurable. A full application queue backpressures network reads. Protocol failures close with 1002, invalid UTF-8 with 1007, oversized input with 1009, and application failure after acceptance with 1011. Empty peer closes are echoed without sending reserved wire codes. Shutdown sends 1001, then cancels cooperative application work within the existing drain stages.

## Reproduce verification

```sh
uv run --locked python -W error -m unittest discover -s tests -v
uv run --locked --group qualification python scripts/compare_websocket.py
uv build
uv run --locked python scripts/check_distributions.py
```

Unit/wire tests cover masking, fragmentation/control interleaving, Unicode, malformed lengths/opcodes, denial, close races, heartbeat expiry and saturated queues. Each installed artifact runs an actual HTTP and WebSocket exchange. The pinned independent client is websockets 17.4 and the reference server is Uvicorn 0.55.0, installed only in the qualification group.

The `WebSocket protocol` workflow runs the frozen official Autobahn image, pinned by digest, against a loopback echo target. Its core profile excludes group 9 performance and groups 12/13 optional compression, which remain separate qualification scopes. Core cases must be OK or INFORMATIONAL, except seven explicitly reviewed echo-ordering cases (3.2, 3.3, 4.1.3/4, 4.2.3/4, 5.15). Their official NON-STRICT outcome permits discarding a queued valid echo when later malformed input immediately fails the connection; closure must still be correct. No other non-strict result is accepted. UTF-8 is validated as wire pieces arrive, including within a single frame. The checker rejects missing reports and incomplete case counts. JSON/HTML reports and target logs are retained. The Python package's legacy Python 2.7 toolchain stays confined to the CI container and never becomes a package runtime dependency. Longer fuzz/load/soak and deployment evidence remain the production-hardening tasks.
