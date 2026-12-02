# HTTP/1.1 core

The server accepts persistent HTTP/1.1 connections and processes pipelined requests in order. Each request receives a fresh ASGI scope and a shallow copy of lifespan state. TCP, Unix/inherited listeners, platform TLS and explicit proxy trust follow the [listener contract](listeners.md); application execution is cooperative.

## Framing and streams

Content-Length and chunked request bodies reach `receive()` incrementally, at most `max_chunk_bytes` per event. An application receives a final event with `more_body=False`; later receives wait for transport disconnect or response completion. Unknown chunk extensions are validated and discarded. Bounded trailers are parsed separately and never merged into application/authentication headers. Framing/authority trailers are rejected.

The parser rejects duplicate Content-Length, TE with CL, repeated/non-final chunked coding, invalid chunk syntax, obsolete folding, control characters and framing fields nominated by Connection. Unknown transfer codings receive 501. Malformed messages close the connection; no unconsumed body is treated as a subsequent request.

Origin-form, absolute-form and OPTIONS asterisk-form are supported. Absolute authority replaces the Host value for application routing, as required by RFC 9112; the actual transport determines the scheme. CONNECT tunneling and HTTP/1.0 remain explicitly unsupported (501/505).

`100 Continue` is sent when the application first consumes an expected body, before any final response output. Rejection without consuming the body closes the connection without an interim 100. A completed response drains any otherwise unread request body before reuse.

Unknown-length persistent responses use chunk coding; explicit close responses may use close-delimited output. ASGI output flushes through drain-based flow control. Content-Length is enforced for body-bearing responses; HEAD and 204/205/304 suppress body bytes. Transfer-Encoding supplied by an application is ignored. Response trailers require `trailers=True`, no Content-Length, and a final `http.response.trailers` event; they have a separate byte budget and reject framing/authentication fields.

## Budgets and shutdown

Defaults: 128 connections, 100 requests per connection, 16 KiB headers/trailers, 1 MiB total request body and 64 KiB read/write pieces. Input buffering uses asyncio flow control and a bounded StreamReader. Overload closes new connections. Configuration rejects invalid/non-finite budgets.

`timeout_request` bounds request-header input and `timeout_body` separately bounds complete body input (10 seconds each by default). `timeout_keep_alive` bounds idle reuse (5 seconds). `timeout_write` bounds each output drain (10 seconds). `timeout_response` bounds cooperative application work (300 seconds), separately allowing SSE to outlive the input deadline. Tune finite limits for the workload. Slow output disconnects; input deadlines receive 408 before response output; application budget exhaustion receives 503 before output. Errors after output close the connection rather than appending a second response.

Shutdown stops accepting and waking idle keep-alive waits, drains active requests for timeout_shutdown, then cancels cooperative work and runs lifespan shutdown. Application tasks must cooperate with cancellation; process-level isolation and recovery belong to serve-runner.

## Evidence

The wire regression suite covers chunk fragmentation/extensions/trailers, pipelining, unread-body draining, expectations, target forms, HEAD/bodyless framing, EOF, slow headers, idle expiry, live SSE and a streamed 4 MiB file with a measured memory bound. `scripts/compare_http.py` compares nine normalized wire cases against pinned Uvicorn and CI retains its JSON transcript. The [security corpus](security-qualification.md), [load profile](load.md) and [stable contract](stability.md) define the additional evidence and its limits.
