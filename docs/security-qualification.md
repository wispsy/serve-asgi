# Protocol and security regression gates

This gate automates the supported HTTP/1.1, ASGI 3.0 with HTTP/WebSocket sub-specification 2.5, and base WebSocket profile. It does not assert complete RFC conformance, production isolation or sustained-load qualification. The protocol basis is [RFC 9112 framing](https://www.rfc-editor.org/rfc/rfc9112.html#name-message-body-length), [RFC 6455 framing/control rules](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5) and the [ASGI HTTP/WebSocket specification](https://asgi.readthedocs.io/en/latest/specs/www.html).

## Reproducible corpus and mutations

`tests/security/http.json` freezes named ambiguity cases: length/transfer-coding conflicts, duplicate and malformed Content-Length, header-name whitespace, duplicated chunked coding, obsolete folding, control characters, duplicate Host and malformed chunk/trailer input. Every request appends a sentinel pipelined request. Metadata cases must fail before application dispatch; body-stream cases may enter the application to read input, but must fail before an application action completes. The sentinel must never become another accepted request on that connection.

`scripts/security_profile.py` adds seeded grammar mutations that preserve a known malformed property while varying lengths, duplicate framing values, control bytes and opaque data. WebSocket mutations vary reserved opcodes/bits, client masking, fragmented controls, invalid UTF-8 and oversized messages. Every malformed frame must close with its expected protocol code without delivering an application message. Generated inputs and connections are bounded; the CLI accepts 1–10000 cases per protocol.

```sh
uv run --locked --group qualification python scripts/security_profile.py --seed 1729 --cases 1000 --nginx /tmp/qualification-ingress/nginx-1.30.8/objs/nginx --reference --output reports/security.json
```

Build the pinned temporary nginx with `scripts/build_ingress.py` first. The ingress subset requires both direct backend and frontend paths to reject ambiguous framing without completing an application action. It does not require every status code or every supported protocol policy to match: nginx may normalize legitimate requests or reject malformed input earlier. The application streaming trailer-policy case remains a direct backend test. HTTP and real-client WebSocket differential fixtures also run against the existing pinned reference server/client; reports record matching supported behavior, never superiority over another server.

Receipts include the seed, mutation count, frozen corpus SHA-256, source commit and case totals. Failure receipts preserve seed/count/error type without request data or credentials. Retain a failing input as a named corpus regression and tie any behavior fix to its issue/PR before updating expectations. Never weaken a rejection expectation merely to make a run pass.

## Existing state/resource gates

Normal and scheduled tests cover response splitting before wire output, trusted/untrusted proxy spoofing, TLS failures, header/body slowloris deadlines, slow-reader backpressure, active-request/TLS saturation, cancellation races and global HTTP/WebSocket drain deadlines. Those focused suites complement the seeded wire corpus. Application qualification separately exercises installed Pretty Notebook and nginx/Unix/proxy composition. Memory/descriptor trends and extended load/soak are ASGI-10.

`security.yaml` uses 64 mutations per protocol on focused pull requests, 1000 on main/scheduled runs, and explicit seed/case inputs for manual runs. Linux/macOS receipts are retained as workflow artifacts. `protocol.yaml` repeats the frozen official Autobahn core image/profile on relevant changes, manual dispatch and a weekly schedule, retaining raw reports checked by `check_autobahn.py`. Existing fragmentation/performance and compression exclusions remain documented in the WebSocket guide; extensions are not silently enabled. These are regression and interoperability gates within the published support limits, not an unconditional security certification.
