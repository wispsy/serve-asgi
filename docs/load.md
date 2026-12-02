# Sustained server qualification

Run an installed server in its own child process with separate loopback load clients:

```sh
uv sync --locked --group qualification
uv run --locked --group qualification python -W error scripts/load_profile.py --seconds 60 --connections 8 --output reports/load.json
```

`--seconds` (0.1–600) applies independently to each of three sequential lanes; `--connections` (1–64) is each lane's concurrency. HTTP returns a checked 1 KiB body over persistent HTTP/1.1. SSE streams eight ordered events with a 2 ms application delay between events. WebSockets echo uniquely numbered binary messages of 1,036 bytes using the pinned independent client, without compression. Every response/message is compared, and every client must progress. This is a transport fixture, without application storage, TLS or ingress costs; the Pretty Notebook profile separately exercises those composition boundaries.

The JSON receipt records source revision/dirty status, profile hash, Python, OS, architecture, CPU model/count and physical memory (or explicit missing metadata). It also includes the computed resource ceilings for the selected concurrency. The client and server share that host's CPU; this is a repeatable regression workload, not a hardware-independent capacity promise. Compare results only for equivalent hardware, versions and settings. Startup includes both server-ready time and process-to-ready time. Throughput is descriptive. Latency uses nearest-rank p50/p95/p99 on the last 4,096 completions per lane; it includes tracing and sampling overhead. It is not a full-run histogram.

The [initial macOS baseline](baselines/load-macos.json) records an actual 60-second run per lane with eight clients. Its dirty flag identifies a pre-commit qualification run; the exact profile hash is retained. CPU/RAM metadata was added on the same host after that run. Subsequent Linux/macOS CI receipts identify the tested committed source. Reproduce this baseline's command before comparing measurements.

The server alone records live Python allocations using tracemalloc, OS peak RSS, tasks, descriptors and public serving counters. A warmed idle persistent connection group establishes incremental live bytes per connection. OS RSS is a process high-water mark, not current RSS or proof of a leak; Python allocations exclude kernel/socket and native allocator storage. Samples run about every 250 ms with collection and retain at most 256 snapshots per lane. End-of-lane samples preserve the retained-memory trend even in longer runs. Missing descriptor capability is explicitly `null`.

## Regression gates

These deliberately generous fixture budgets catch incorrect accounting, unbounded retention and stalled cleanup on shared runners. They do not set a production SLO:

| Measurement | Gate |
| --- | --- |
| Correctness/order | Every checked operation matches; every client progresses |
| p99 completion | ≤5 seconds per lane |
| Idle traced memory | ≤1 MiB incremental per connection |
| Live traced memory | Startup +32 MiB +1 MiB/client |
| OS peak RSS | Startup +128 MiB +1 MiB/client |
| Retained allocations | Warmed idle +8 MiB after each lane |
| Tasks | Startup +12/client +32 |
| Descriptors | Startup +4/client +16 when available |
| Cleanup | Zero connections between lanes and zero connections/requests after stop |
| Shutdown | ≤2 seconds, including blocked slow-reader bodies |

The final slow-reader group sends four 4 MiB streams without consuming responses. Transports and application output use the configured finite buffers. The profile then drains at a 300 ms cooperative server deadline, closes its owned connections and checks the server exit. Failed gates return nonzero and still save the measurements collected so far plus a redacted failure type. CI uploads this receipt with `always()`.

PRs run two seconds/lane; main runs 60 seconds/lane; the weekly schedule runs 300 seconds/lane. Manual runs select duration/concurrency. Receipts are retained as Actions artifacts with the exact source, workload and thresholds. Longer profiles increase observation time rather than remove resource gates. These bounded runs support their recorded duration and workload; they are not evidence of indefinite uptime. To investigate a failure, preserve its artifact, reproduce the exact settings on comparable hardware, inspect the task/descriptor/retained-memory windows, and fix correctness or retention before considering a budget change.
