# serve-asgi

A composable ASGI application server with explicit protocol and resource guarantees.

Python >=3.14. Linux and macOS are the initial qualification targets. No external Python runtime dependencies. The current 0.1.0 source label is unreleased; the initial APIs are a bounded developer foundation.

See [getting started and supported behavior](docs/README.md), the [coordinated implementation plan](IMPLEMENTATION_PLAN.md), and [Project 32](https://github.com/orgs/wispsy/projects/32).

```sh
uv sync --locked
uv run serve-asgi --help
uv run python -m unittest discover -s tests -v
```

[Development and releases](docs/development.md) describes testing, artifact checks and Trusted Publishing. Protocol/security/production claims depend on their explicit qualification issues.

[Sustained load and resource qualification](docs/load.md) provides isolated HTTP/SSE/WebSocket measurements, finite regression budgets and retained soak receipts.

[Configuration and operator guide](docs/operator-guide.md) covers strict TOML/CLI precedence, redacted diagnostics, certificates, tuning and incident/upgrade exercises.

[Core compatibility and guarantees](docs/stability.md) records the v1 API, supported protocol/platform matrix and stable qualification boundaries.
