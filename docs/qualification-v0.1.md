# v0.1 developer qualification

This is the initial foundation qualification baseline, not a production or publication claim. Subsequent feature changes have their own tests and milestones. The first stable package release is 1.0.0; this guide preserves the earlier foundation review.

## Reproduce

```sh
uv sync --locked
uv run --locked python -W error -m unittest discover -s tests -v
uv build
uv run --locked python scripts/check_distributions.py
```

The distribution check builds isolated installations of both the wheel and source archive outside the checkout. It verifies name/version/Python/license/dependency metadata, the documented API example and console entry point, then runs `test_server.py` from the installed package with isolated import paths. The suite exercises HTTP/ASGI scopes, bounded framing, application failures, deadlines and cooperative draining. Linux/macOS CI runs these same commands. Source and CI receipts belong to the linked qualification issue/PR; a passing earlier source does not qualify a later artifact automatically.

## Release review checklist

- [x] Public exports and documented examples match the foundation API.
- [x] Runtime dependencies remain empty; build tools and reference implementations are development-only.
- [x] Finite capacities, failure behavior and platform limitations are documented.
- [x] Wheel and source installations exercise real runtime behavior and CLI status codes.
- [x] Linux/macOS verification is encoded in CI.
- [x] Installation/rollback uses explicit artifact versions in a fresh environment; retain the existing application stack until deployment qualification.

The [1.0.0 release task](https://github.com/wispsy/serve-asgi/issues/29) records the selected source, publication and registry verification separately from this foundation checklist.

A rollback uses the previously verified wheel in a new environment, reruns its smoke, then replaces the service only after success. These ephemeral foundation runtimes provide no durable-state schema migration. Never overwrite a published version.

See [release notes](../CHANGELOG.md), [public behavior](README.md), and [release procedure](development.md).

## HTTP compatibility transcript

```sh
uv run --locked --group qualification python scripts/compare_http.py --output reports/http-profile.json
```

The pinned development-only reference is Uvicorn 0.55.0. Six real-wire cases compare normalized status, decoded body and repeated Set-Cookie values: GET, fragmented POST, Unicode path/raw query, repeated Cookie, HEAD and 204. Both artifacts execute the same supported profile. Linux CI retains the JSON transcript; Linux/macOS both exercise the installed server. This is a limited interoperability profile, not complete HTTP conformance.

| Foundation feature outside the profile | Foundation response | Owning expansion |
| --- | --- | --- |
| Chunked request | 501 | ASGI-04 |
| Expect header | 417 | ASGI-04 |
| Keep-alive/pipelining | close after first response | ASGI-04 |
| WebSocket upgrade | 501 | ASGI-05 |
| Duplicate length or TE with CL | 400 | Intentionally strict framing rejection |
| HTTP/1.0 | 505 | Explicit support decision, not implicit downgrade |

These values describe the qualified foundation baseline. Later protocol tasks update current behavior and tests; the issue/PR source revision identifies the original evidence.
