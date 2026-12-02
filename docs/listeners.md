# Listeners, TLS and proxy trust

TCP uses `Config(host=..., port=...)`. The Python API also accepts an injected listener:

```python
from serve_asgi import Config, Listener, Server

Server("serve_asgi.demo:app", Config(), listener=Listener(path="/run/app/app.sock", mode=0o600)).run()
# A supervisor may instead pass an already listening TCP or Unix descriptor:
# Server(app, listener=Listener(fd=inherited_fd)).run()
```

The Unix parent directory must already exist. Binding refuses existing files, symlinks and sockets. Permissions are applied before accepting; shutdown and startup failure remove only the socket inode created by this listener. Replacement paths are preserved. Secure the directory against other users; choose permissions for the ingress service explicitly. Unix ASGI `client` and `server` addresses are `None`.

An inherited descriptor must identify a bound, unconnected stream socket, normally already listening. The event loop calls listen and marks its shared socket nonblocking. The server duplicates it and owns only the duplicate. The parent owns its original descriptor and Unix path cleanup. This seam supports a POSIX supervisor's `pass_fds` and systemd socket activation; serve-asgi does not import the supervisor or interpret `LISTEN_PID`/`LISTEN_FDS`. serve-runner's worker handoff will consume the same seam in RUN-05. Fork/spawn and readiness remain the supervisor's responsibility. Linux/macOS are the qualified targets.

CLI equivalents are `--unix PATH` and `--fd NUMBER` (mutually exclusive); host/port configure only the default TCP listener.

## TLS

Inject `ssl_context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)` after `load_cert_chain()`, or use `--certfile CERT --keyfile KEY`. TLS framing, certificate validation and cryptography belong to Python/OpenSSL. Context policy, certificate lifecycle and client authentication belong to the caller. Finite `timeout_tls_handshake` and `timeout_tls_shutdown` bound negotiation/closure. HTTP/WebSocket scopes use `https`/`wss` for TLS transports. TLS failures never invoke the application. Ingress may terminate HTTP/2 or HTTP/3 and forward HTTP/1.1; the server itself speaks HTTP/1.1.

## Trusted proxy profile

By default all proxy headers are ignored. Configure an immutable `trusted_proxies=("127.0.0.1", "10.0.0.0/8")` or repeat `--trusted-proxy IP_OR_CIDR`. Unix peers require the separate `"unix"` entry and a protected socket path. Avoid broadly trusting networks with untrusted clients.

Only a trusted immediate socket peer can supply `X-Forwarded-For` and a single `X-Forwarded-Proto: http|https`. The address chain is walked right to left, skipping trusted hops and selecting the first untrusted address (the leftmost when all are trusted); the forwarded client port becomes zero. Duplicate fields, non-IP chain entries and invalid schemes from trusted peers return 400. Ingress must overwrite the scheme and append the actual client address to the chain. Raw headers remain in the scope. `Forwarded`, forwarded host and forwarded prefix are unsupported; Host/root-path policy stays explicit and application-owned.
