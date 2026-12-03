# Release notes

## 1.0.0 — 2026-12-03

First stable release of the documented core API and compatibility policy. CPython 3.14 on Linux/macOS is the qualified platform matrix; base runtime dependencies remain empty. All changes below are included in this release.

### Core stable contract

- Versioned public constructors/methods/dataclasses, coroutine boundaries and expanded ASGI type alias contract checks from source and installed artifacts.
- Compatibility/deprecation and private security reporting policy with explicit supported protocol/platform limits.
- Stable qualification review across installation, conformance, security, finite load/soak and installed application rollback.

### Operator configuration

- Strict TOML and complete CLI budget configuration with explicit precedence and validation-only checks.
- Structured JSON serving logs omit exception text; operator guidance covers trust, capacity, telemetry and rollback.

### Sustained load qualification

- Isolated HTTP/SSE/WebSocket workloads with correctness, latency, task, descriptor, memory and drain gates.
- Linux/macOS short PR checks, extended main/scheduled/manual profiles and retained failure receipts.

### Security qualification

- Frozen and seeded HTTP/WebSocket rejection corpora, sentinel pipeline guards and response-splitting regression coverage.
- Linux/macOS ingress/reference agreement receipts and scheduled/manual security and Autobahn core workflows.

### Application qualification

- Pinned installed Pretty Notebook profile over inherited TCP and Unix/nginx ingress, with actual auth, publication, upload/download, restart and retained-stack rollback checks.
- Isolated candidate/rollback environments and sanitized source/artifact receipts on Linux/macOS.

### Operational budgets

- Admit TLS negotiations within the connection budget; cap global active requests and transport buffering.
- Bound body/interim-output deadlines and abort remaining HTTP/WebSocket work at the global drain deadline.
- Separate lifecycle liveness/readiness and expose immutable events with request/connection correlation.

### Listener composition

- Unix and inherited TCP/Unix listeners with explicit ownership and safe path cleanup.
- Injected platform TLS contexts, bounded handshakes and explicit reverse proxy address/scheme trust.

### WebSocket core

- RFC 6455 base framing and ASGI 2.5 messages, bounded queues, fragmentation, heartbeat and close handling.
- Independent client/server interoperability and a pinned Autobahn core workflow.

### Core HTTP

- Persistent ordered HTTP/1.1, incremental/chunked input, expectations, trailers, SSE and bounded file streaming.
- Separate input, response, idle and write deadlines; transport EOF observation preserves pipelined bytes.

### Package foundations

- Standalone Python >=3.14 package with no external runtime dependencies.
- Documented HTTP/ASGI scopes, bounded framing, application failures, deadlines and cooperative draining.
- Locked build, Linux/macOS checks, isolated wheel/source execution and OIDC publishing workflow.

Qualification receipts cover their declared workloads and durations. See the [stable core contract](docs/stability.md) for supported guarantees and limits. Production deployment requires its own application-specific verification and authorization.
