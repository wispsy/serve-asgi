# serve-asgi

A composable ASGI application server with explicit protocol and resource guarantees.

Python >=3.14, with CPython 3.14 on Linux and macOS qualified. No external Python runtime dependencies. Version 1.0.0 establishes the documented stable core API and compatibility policy.

See [getting started and supported behavior](docs/README.md), the [coordinated implementation plan](IMPLEMENTATION_PLAN.md), and [Project 32](https://github.com/orgs/wispsy/projects/32).

Install the stable release with Python 3.14+:

```sh
python -m pip install serve-asgi==1.0.0
```

For source development:

```sh
uv sync --locked
uv run serve-asgi --help
uv run python -m unittest discover -s tests -v
```

[Development and releases](docs/development.md) describes testing, artifact checks and Trusted Publishing. Protocol/security/production claims depend on their explicit qualification issues.

[Sustained load and resource qualification](docs/load.md) provides isolated HTTP/SSE/WebSocket measurements, finite regression budgets and retained soak receipts.

[Configuration and operator guide](docs/operator-guide.md) covers strict TOML/CLI precedence, redacted diagnostics, certificates, tuning and incident/upgrade exercises.

[Core compatibility and guarantees](docs/stability.md) records the v1 API, supported protocol/platform matrix and stable qualification boundaries.
