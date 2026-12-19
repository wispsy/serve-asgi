<table>
  <tr>
    <td><img src="https://raw.githubusercontent.com/wispsy/serve-asgi/main/docs/assets/serve-asgi-avatar.png" width="75" alt="serve-asgi mark" /></td>
    <td>
      <h1>serve-asgi</h1>
      <a href="https://github.com/wispsy/serve-asgi/actions/workflows/ci.yaml"><img src="https://img.shields.io/badge/CI%20%F0%9F%8D%91-private-blue" alt="CI 🍑 | private" /></a>
      <a href="https://pypi.org/project/serve-asgi/"><img src="https://img.shields.io/pypi/v/serve-asgi" alt="pypi | version" /></a>
      <a href="#quickstart"><img src="https://img.shields.io/badge/python-3.14%2B-blue" alt="python | 3.14+" /></a>
    </td>
  </tr>
</table>

A composable ASGI application server with explicit protocol and resource guarantees.

Python >=3.14, with CPython 3.14 on Linux and macOS qualified. No external Python runtime dependencies. Version 1.0.0 establishes the documented stable core API and compatibility policy.

See [getting started and supported behavior](https://github.com/wispsy/serve-asgi/blob/main/docs/README.md), the [coordinated implementation plan](IMPLEMENTATION_PLAN.md), and [Project 32](https://github.com/orgs/wispsy/projects/32).

## Quickstart

Install the stable release with Python 3.14 or later and check the available commands.

```sh
python -m pip install serve-asgi==1.0.1
serve-asgi --help
```

In a compatible [Evok](https://github.com/wispsy/evok) project, run
`ev add serve-asgi` followed by `ev install`.

For source development:

```sh
uv sync --locked
uv run serve-asgi --help
uv run python -m unittest discover -s tests -v
```

[Development and releases](https://github.com/wispsy/serve-asgi/blob/main/docs/development.md) describes testing, artifact checks and Trusted Publishing. Protocol/security/production claims depend on their explicit qualification issues.

[Sustained load and resource qualification](https://github.com/wispsy/serve-asgi/blob/main/docs/load.md) provides isolated HTTP/SSE/WebSocket measurements, finite regression budgets and retained soak receipts.

[Configuration and operator guide](https://github.com/wispsy/serve-asgi/blob/main/docs/operator-guide.md) covers strict TOML/CLI precedence, redacted diagnostics, certificates, tuning and incident/upgrade exercises.

[Core compatibility and guarantees](https://github.com/wispsy/serve-asgi/blob/main/docs/stability.md) records the v1 API, supported protocol/platform matrix and stable qualification boundaries.
