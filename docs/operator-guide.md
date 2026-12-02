# Server configuration and operations

Configuration precedence is `Config` defaults, an explicitly named TOML file, then explicit CLI options. No ambient configuration or environment variables are read. Every `Config` field is available in `[server]` and as a hyphenated CLI option; `trusted_proxies` is an array in TOML and repeated `--trusted-proxy` options on the CLI replace that array. Unknown tables/keys, booleans for numeric fields, nonfinite deadlines and conflicting Unix/inherited listeners are rejected. There is no live mutation of a running server's immutable configuration.

```toml
[server]
app = "serve_asgi.demo:app"
host = "127.0.0.1"
port = 8000
lifespan = "on"
limit_concurrency = 128
limit_requests = 64
max_body_bytes = 1048576
timeout_request = 10.0
timeout_response = 300.0
timeout_shutdown = 5.0
trusted_proxies = []
log_format = "json"
log_level = "INFO"
```

```sh
serve-asgi --config serve.toml --check-config
serve-asgi --config serve.toml --port 8001
serve-asgi --check-app serve_asgi.demo:app
```

`--check-config` validates structure without importing application code, reading certificates or binding a socket. `--check-app` checks the import separately. `load_settings(path, overrides={...})` offers the same precedence to embedders. File-relative Unix/certificate/key paths resolve beside the TOML; paths explicitly supplied on the CLI resolve from the working directory. CLI error output omits rejected values. Preserve the reviewed file and artifact identity with a deployment receipt.

## Certificates and ingress trust

For direct TLS, set both `certfile` and `keyfile` to protected files; the runtime uses the platform TLS implementation. Never place private key contents, passphrases or tokens in TOML/arguments. Provision certificate chains and renewal outside the server, verify expiry and hostname with a client, then replace the context by restarting or rolling the owning process. Keep the previous valid certificate and application artifact available for rollback. Python embedders may inject an `ssl.SSLContext` for their own key-loading policy.

Prefer a private loopback or protected Unix listener behind ingress. Forwarded client/scheme fields are accepted only from configured immediate proxy IP/CIDRs (or explicitly trusted `unix`). Restrict access to that listener independently; an allowlist is not authentication. Do not trust arbitrary forwarded headers or add a broad network solely to resolve a scheme mismatch. See [listener ownership, TLS and proxy trust](listeners.md). Inherited descriptors stay owned by their injector.

## Capacity and timeout tuning

Start with the [measured load profile](load.md), then qualify the application's actual mix. Size `limit_concurrency` for active plus idle/TLS connections, `limit_requests` for active HTTP/WebSocket work, and per-link buffers/queues for the memory budget. Include OS buffers, application allocations and all worker processes. Increasing a queue delays overload; it does not increase service capacity. Monitor admission rejections, queue pressure, p95/p99 latency, RSS and descriptors together.

Use `timeout_request` for complete headers, `timeout_body` for the complete input, `timeout_write` for each bounded output and `timeout_response` for the application response. SSE/long work needs a deliberate response deadline; WebSocket idle/ping/pong budgets are separate. Keep ingress and process-supervisor drain windows longer than server drain plus lifespan cleanup, with an outer hard process termination budget. Exercise slow consumers and cancellation before increasing limits. [Resource budgets](operations.md) records exact ownership and overflow behavior.

## Health, metrics, logs and traces

`server.status.live` describes the serving lifecycle; `ready` requires completed startup and stops immediately on drain. Application/database readiness remains application-owned. Route health through an explicitly authorized application endpoint when needed.

Inject `observer=callback` to map immutable `ServerEvent` counters and gauges into an existing metrics system. Event request/connection IDs also appear in `scope['extensions']['serve_asgi.correlation']`; application instrumentation can associate these with its trace context. Trace headers and credentials are not read into logs. Observers run synchronously: use a bounded exporter, keep callbacks short and count exporter drops separately. Exporter failures are isolated; no exporter or telemetry service is required.

CLI JSON logs contain fixed lifecycle event/error names, level, generated correlation IDs and counts. Application failure and observer exception messages/tracebacks are omitted to protect credentials; application logging needs its own sanitization policy. Library logging stays under `serve_asgi`. Avoid high-cardinality metric labels for request IDs; use them only for correlated logs/traces.

## Incident and upgrade exercises

1. Validate a copy of the intended file, check the application import in the installed environment and probe a candidate listener before routing traffic. An import check does not prove application readiness.
2. On 503/admission failures, compare connections/requests with their limits and inspect application latency, queue depth and memory. On stalls, identify which header/body/write/response/WebSocket deadline fired using a sanitized client reproduction. Preserve counts and correlation IDs, never raw auth headers or bodies.
3. For TLS or wrong client/scheme reports, verify certificate/chain/expiry and the immediate peer trust boundary; test an untrusted forged forwarded header before changing trust.
4. Request drain; verify readiness becomes false, admitted responses finish or cancel within the documented window, and descriptors/tasks return to baseline. Keep the old process/artifact available until replacement probes pass.
5. Roll back using the previous reviewed artifact/configuration and repeat readiness and a real request. Durable application migration/backup and process orchestration are owned by the application and supervisor; this package does not restore state.

Focused configuration and wire-level redaction exercises run in `tests/test_settings.py`; lifecycle/drain exercises are in `tests/test_budgets.py`. Publication and production routing remain explicit operator actions.
