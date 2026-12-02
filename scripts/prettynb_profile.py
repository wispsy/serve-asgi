"""Reusable real-HTTP fixtures for a pinned installed Pretty Notebook profile."""

import argparse
import asyncio
import contextlib
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import urlencode


class Reply:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, dict((k.lower(), v) for k, v in headers), body

    def json(self):
        return json.loads(self.body)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=10)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def request(address, method, path, *, value=None, data=None, headers=None):
    fields = {"Host": "localhost", "Connection": "close", **(headers or {})}
    if value is not None:
        data = json.dumps(value).encode()
        fields["Content-Type"] = "application/json"
    connection = UnixHTTPConnection(address) if isinstance(address, Path) else http.client.HTTPConnection(*address, timeout=10)
    try:
        connection.request(method, path, body=data, headers=fields)
        response = connection.getresponse()
        return Reply(response.status, response.getheaders(), response.read())
    finally:
        connection.close()


def publication(content, name="qualified"):
    digest = hashlib.sha256(content.encode()).hexdigest()
    return {"name": name, "content": content, "source_hash": digest,
            "rendered_hash": digest, "renderer_fingerprint": "f" * 64}


class Site:
    def __init__(self, manifest, directory, *, unix=False):
        self.manifest, self.directory = manifest, directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state = directory / "state"
        self.unix = unix
        self.socket = None
        if unix:
            self.address = directory / "site.sock"
        else:
            self.socket = socket.socket()
            self.socket.bind(("127.0.0.1", 0))
            self.socket.listen(128)
            self.address = self.socket.getsockname()
        self.process = self._log = None
        self.worker_script = Path(__file__).resolve()
        self.worker_arguments = []
        self._environment = {**os.environ, "JWT_SECRET": secrets.token_urlsafe(40), "JWT_ALGO": "HS256",
            "PRETTYNB_BOOTSTRAP_TOKEN": secrets.token_urlsafe(40), "PRETTYNB_DATA_DIR": str(self.state),
            "PRETTYNB_DATABASE_URL": "sqlite://" + str(self.state / "db.sqlite3"),
            "PRETTYNB_ALLOWED_HOSTS": "localhost,127.0.0.1", "PRETTYNB_WEB_FRAMEWORK": "expose-api",
            "PRETTYNB_ASSET_MODE": "local", "PRETTYNB_URL_PREFIX": ""}

    def start(self, backend="candidate"):
        if self.process is not None:
            raise RuntimeError("site is already running")
        python = self.manifest["profiles"][backend]
        web = self.manifest["web"]
        descriptors = (self.socket.fileno(),) if self.socket is not None else ()
        if backend == "rollback":
            if self.unix:
                raise ValueError("the retained rollback fixture uses the inherited TCP listener")
            command = [python, "-I", "-m", "gunicorn", "main:api", "--no-control-socket", "--workers", "1",
                       "--worker-class", "uvicorn_worker.UvicornWorker", "--bind", f"fd://{self.socket.fileno()}", "--log-level", "error"]
        else:
            command = [python, "-I", str(self.worker_script), "--worker", "--web", web, *self.worker_arguments]
            command += ["--unix", str(self.address)] if self.unix else ["--fd", str(self.socket.fileno())]
        self._log = (self.directory / "application.log").open("a")
        self.process = subprocess.Popen(command, cwd=web, env=self._environment, pass_fds=descriptors,
                                        start_new_session=True, stdout=self._log, stderr=self._log)
        deadline = time.monotonic() + 30
        try:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("application exited before readiness; inspect the private application log")
                try:
                    if request(self.address, "GET", "/healthz").status == 200:
                        return self
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(0.03)
            raise TimeoutError("application did not become healthy")
        except BaseException:
            self.stop()
            raise

    def stop(self):
        if self.process is not None:
            try:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGTERM)
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(self.process.pid, signal.SIGKILL)
                    self.process.wait(timeout=5)
            finally:
                self.process = None
                self._log.close()
                self._log = None

    def close(self):
        self.stop()
        if self.socket is not None:
            self.socket.close()


class Ingress:
    """A private foreground nginx with no host service installation."""

    def __init__(self, executable, upstream, directory):
        self.executable, self.directory = executable, directory
        directory.mkdir(mode=0o700)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.address = reservation.getsockname()
        target = f"http://unix:{upstream}:" if isinstance(upstream, Path) else f"http://{upstream[0]}:{upstream[1]}"
        self.config = directory / "nginx.conf"
        self.config.write_text(f'''daemon off;
master_process off;
pid {directory}/nginx.pid;
error_log {directory}/error.log warn;
events {{ worker_connections 64; }}
http {{
  access_log off;
  client_body_temp_path {directory}/body;
  proxy_temp_path {directory}/proxy;
  server {{
    listen 127.0.0.1:{self.address[1]};
    client_max_body_size 16m;
    location / {{
      proxy_pass {target};
      proxy_http_version 1.1;
      proxy_set_header Connection "";
      proxy_set_header Host $http_host;
      proxy_set_header X-Forwarded-For $remote_addr;
      proxy_set_header X-Forwarded-Proto $scheme;
      proxy_read_timeout 10s;
    }}
  }}
}}
''')
        self.process = self._log = None

    def __enter__(self):
        self._log = (self.directory / "process.log").open("w")
        command = [str(self.executable), "-p", str(self.directory), "-c", str(self.config)]
        try:
            subprocess.run([*command, "-t"], stdout=self._log, stderr=self._log, check=True)
            self.process = subprocess.Popen(command, stdout=self._log, stderr=self._log, start_new_session=True)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("qualification ingress exited")
                try:
                    if request(self.address, "GET", "/healthz").status == 200:
                        return self
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(0.02)
            raise TimeoutError("qualification ingress did not become ready")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self._log is not None:
            self._log.close()


def populate(site, *, address=None):
    address = address or site.address
    def call(method, path, expected, **options):
        response = request(address, method, path, **options)
        if response.status != expected:
            raise AssertionError(f"{method} {path}: expected {expected}, received {response.status}")
        return response
    call("GET", "/api/users/me", 401)
    call("GET", "/absent-qualification-route", 404)
    call("GET", "/healthz", 400, headers={"Host": "untrusted.example"})
    password = secrets.token_urlsafe(20)
    call("POST", "/api/users", 200, value={"username": "qualification-owner", "password_hash": password},
         headers={"X-PRETTYNB-Bootstrap-Token": site._environment["PRETTYNB_BOOTSTRAP_TOKEN"]})
    token = call("POST", "/api/token", 200, data=urlencode({"username": "qualification-owner", "password": password}),
                 headers={"Content-Type": "application/x-www-form-urlencoded"}).json()["access_token"]
    authenticated = {"Authorization": "Bearer " + token}
    call("GET", "/api/users/me", 200, headers=authenticated)
    call("PUT", "/api/publishing/publication", 422, headers=authenticated, value={})
    body = "<h1>Qualified persistent content</h1>"
    created = call("PUT", "/api/publishing/publication", 201,
                   headers={**authenticated, "If-None-Match": "*"}, value=publication(body))
    assert created.headers["etag"]
    call("PUT", "/api/publishing/publication", 412, headers={**authenticated, "If-None-Match": "*"}, value=publication(body))
    image = b"\x89PNG\r\n\x1a\n" + b"fixture-image" * 100000
    boundary = "qualification-boundary"
    multipart = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="qualified.png"\r\nContent-Type: image/png\r\n\r\n'.encode()
                 + image + f"\r\n--{boundary}--\r\n".encode())
    call("POST", "/api/image", 201, data=multipart,
         headers={**authenticated, "Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert call("GET", "/static/imgs/qualified.png", 200).body == image
    assert call("HEAD", "/static/imgs/qualified.png", 200).body == b""
    assert call("GET", "/static/imgs/qualified.png", 206, headers={"Range": "bytes=0-7"}).body == image[:8]
    call("POST", "/forms/contact", 303, data=urlencode({"email_address": "fixture@example.test", "email_message": "Retained inbox"}),
         headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert call("GET", "/api/forms/contact/submissions", 200, headers=authenticated).json()[0]["payload"]["email_message"] == "Retained inbox"
    verify(site, authenticated, address=address)
    return authenticated


def verify(site, authenticated, *, address=None):
    address = address or site.address
    assert request(address, "GET", "/healthz").status == 200
    assert b"Qualified persistent content" in request(address, "GET", "/qualified").body
    assert request(address, "GET", "/api/users/me", headers=authenticated).status == 200
    assert request(address, "GET", "/static/imgs/qualified.png").status == 200
    result = request(address, "GET", "/api/publishing/inventory", headers=authenticated)
    assert result.status == 200 and result.json()["pages"][0]["pub_name"] == "qualified.html"


async def worker(arguments):
    import prettynb
    import serve_asgi
    assert "site-packages" in prettynb.__file__ and "site-packages" in serve_asgi.__file__
    assert all(importlib.util.find_spec(name) is None for name in ("uvicorn", "gunicorn", "fastapi", "starlette"))
    sys.path.insert(0, str(arguments.web))
    from main import api
    from serve_asgi import Config, Listener, Server
    async def application(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/__qualification__/scope":
            payload = json.dumps({"scheme": scope["scheme"], "client": scope["client"]}).encode()
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": payload})
            return
        async def identify(event):
            if event["type"] == "http.response.start":
                event = {**event, "headers": [*event.get("headers", ()), (b"x-test-worker", str(os.getpid()).encode())]}
            await send(event)
        await api(scope, receive, identify)
    listener = Listener(path=arguments.unix) if arguments.unix else Listener(fd=arguments.fd)
    server = Server(application, Config(lifespan="on", max_body_bytes=16 * 1024 * 1024,
                    trusted_proxies=("unix",) if arguments.unix else (), timeout_shutdown=2), listener=listener)
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, server.shutdown)
    loop.add_signal_handler(signal.SIGINT, server.shutdown)
    await server.serve()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", required=True)
    parser.add_argument("--web", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fd", type=int)
    group.add_argument("--unix", type=Path)
    asyncio.run(worker(parser.parse_args()))
