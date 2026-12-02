# ASGI server compatibility and guarantees

This is the v1 core contract selected for release qualification. The source version remains the unreleased `0.1.0` scaffold until a separately authorized version/publication change. HTTP/2/3 termination may remain at ingress; implementing those protocols in this server is a separate future decision.

## Supported APIs and compatibility

The root `serve_asgi.__all__` exports form the supported Python surface: ASGI callable/event aliases, immutable configuration/settings, explicit application loading, lifespan execution, listener ownership, server lifecycle and diagnostics. `tests/contracts/public-api-v1.json` records constructor/public method/property signatures, dataclass layout/mutability, coroutine boundaries and expanded type aliases. Source and both independently installed distributions check the fixture. Private HTTP/WebSocket codecs and direct mutation of private task/transport state are outside this surface. CLI configuration and exit statuses remain documented in the [operator guide](operator-guide.md).

After the first stable release, compatible additions use minor releases and corrective changes use patch releases. Removal, incompatible signatures, incompatible configuration/wire changes or changed lifecycle meanings require a major release. Deprecations identify a replacement/migration in release notes and remain supported for at least two minor releases and six months, whichever is longer, before removal in a major release. Urgent security restrictions may shorten that window with an explicit advisory/release note. Contract fixture changes require compatibility review plus affected behavior checks.

Strict TOML rejects unknown fields. Deploy matched configuration/code before using new options; an added field is not automatically understood by an older binary. Configuration is immutable per server instance; certificates/listeners/application imports are explicit. There is no automatic secret/environment discovery. The server and application execute on one owning event loop. CPython 3.14 on Linux/macOS is qualified; later Python minors require separate CI evidence. Windows and alternate interpreters are not qualified.

## Protocol and resource contract

| Surface | Supported boundary | Evidence |
| --- | --- | --- |
| ASGI | ASGI 3.0 callable, HTTP/WebSocket sub-specification 2.5, lifespan 2.0; shallow lifespan-state copies and one loop. | foundation/server/WebSocket tests; installed actual exchanges |
| HTTP | Documented HTTP/1.1 streaming/chunking/keep-alive/pipelining/trailers/expectations and response-length rules. HTTP/1.0 and CONNECT tunneling are refused. | [HTTP profile](http.md), pinned Uvicorn comparison, malformed framing corpus |
| WebSocket | RFC 6455 base framing/handshake, text/binary, masking, fragmentation, controls/UTF-8/close. No compression or HTTP denial-response extension. | real independent clients and frozen [Autobahn core profile](websocket.md) |
| Transport | TCP, protected Unix paths, borrowed inherited-descriptor duplication and platform `ssl.SSLContext`; explicit immediate-proxy trust. | listener/TLS/proxy tests and installed nginx application profile |
| Admission/buffers | Finite connection/request, input/output/message/queue capacities; explicit overload and input/body/idle/write/response/heartbeat deadlines. | budget/saturation/slowloris/slow-reader/cancellation tests |
| Drain | Stop admission and readiness, drain admitted cooperative work, close/cancel within configured stages, then lifespan shutdown. Borrowed listeners remain caller-owned. | budget tests, load cleanup and runner handoff evidence |
| Observability | Immutable status/events with generated correlation IDs and sanitized fixed metadata. Application logs/authentication/readiness remain application-owned. | settings/redaction and observer failure tests |

This is qualification of the documented profile, not an assertion of every optional RFC feature. The frozen Autobahn core run excludes performance and optional compression groups. Its seven explicitly reviewed NON-STRICT echo-ordering cases remain allowed only under the existing checker; new non-strict/failing outcomes fail qualification. INFORMATIONAL cases are retained distinctly. Do not translate those reviewed outcomes into an unconditional all-tests-strict claim.

Transport backpressure and cooperative asyncio deadlines cannot preempt blocking application code or uninterruptible kernel work. The process owner supplies an outer termination/isolation budget. TLS crypto/certificate lifecycle belongs to Python/OpenSSL and the operator. Trusted proxy configuration does not authenticate an end user. Persisted application state and backup/rollback remain application/runner-owned.

## Qualification matrix and reproduction

```sh
uv run --locked python -W error -m unittest discover -s tests -p test_public_api.py -v
gh workflow run ci.yaml --ref test/ASGI-12-stable-guarantees
gh workflow run protocol.yaml --ref test/ASGI-12-stable-guarantees
gh workflow run security.yaml --ref test/ASGI-12-stable-guarantees -f cases=1000 -f seed=1729
gh workflow run load.yaml --ref test/ASGI-12-stable-guarantees -f seconds=120 -f connections=16
gh workflow run application.yaml --ref test/ASGI-12-stable-guarantees
```

The source/wheel/source-archive matrix runs on Linux/macOS with empty base runtime dependencies, metadata/license/console smokes, HTTP and WebSocket comparison. Independent workflows retain frozen Autobahn reports, seeded framing/proxy/ingress security evidence, 120 seconds per HTTP/SSE/WebSocket load lane and installed Pretty Notebook/nginx/prior-stack rollback. The application workflow also builds the selected runner and gateway wheels and runs the four-worker IPC/shared-state/restoration topology with this candidate server; its separate composition receipt identifies all wheel hashes. The runner and gateway stable qualification issues supply their own composition, restoration and delivery receipts. Keep exact run URLs/head SHAs, artifact hashes and workload settings in the owning issue/PR; selected-revision qualification requires all applicable gates to pass.

The [load profile](load.md) gates checked payload/order, client progress, p99 completion at most five seconds, bounded allocation/task/descriptor trends, empty post-stop counters and shutdown within two seconds for its slow-reader fixture. The configured drain in that fixture is 300 ms; these measured regression thresholds are not universal deployment SLOs or indefinite-uptime evidence. Installed tests prove the selected artifacts can run independently, not registry publication or deterministic byte-for-byte builds.

Re-run affected evidence after behavior or integration changes; passing unchanged protocol/runtime receipts may remain linked when only policy material changes. Preserve failures and reproduce their exact source/settings before changing budgets or corpus expectations. For deployment, retain reviewed artifacts/configuration, verify application readiness before ingress changes, and rehearse the application's actual migrations and rollback. Follow [SECURITY.md](../SECURITY.md) for private reports. Publication and production activation remain separate authorized operations.
