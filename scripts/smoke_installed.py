import asyncio
import serve_asgi
from serve_asgi.demo import app
assert "site-packages" in serve_asgi.__file__
assert serve_asgi.load_app("serve_asgi.demo:app") is app
async def smoke():
    async with serve_asgi.Lifespan(app, serve_asgi.Config(lifespan="on")):
        pass
    server = serve_asgi.Server(app, serve_asgi.Config(port=0, lifespan="on"))
    task = asyncio.create_task(server.serve())
    await asyncio.wait_for(server.started.wait(), 3)
    try:
        reader, writer = await asyncio.open_connection(*server.address[:2])
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 3)
        assert response.startswith(b"HTTP/1.1 200") and response.endswith(b"Hello from serve-asgi!\n")
        writer.close()
        await writer.wait_closed()
        reader, writer = await asyncio.open_connection(*server.address[:2])
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
        await writer.drain()
        assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 101")
        mask = b"abcd"
        writer.write(b"\x81\x85" + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(b"hello")))
        assert await reader.readexactly(7) == b"\x81\x05hello"
        close = b"\x03\xe8"
        writer.write(b"\x88\x82" + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(close)))
        assert await reader.readexactly(4) == b"\x88\x02\x03\xe8"
        writer.close()
        await writer.wait_closed()
    finally:
        server.shutdown()
        await asyncio.wait_for(task, 3)
asyncio.run(smoke())

import runpy
from pathlib import Path
profile = runpy.run_path(str(Path(__file__).with_name("http_profile.py")))
assert len(asyncio.run(profile["exercise"]())) == 9

import subprocess
import sys
result = subprocess.run([sys.executable, "-I", "-m", 'serve_asgi', *['--check-app', 'serve_asgi:missing']], capture_output=True)
assert result.returncode == 2

assert serve_asgi.load_settings(overrides={"port": 0, "limit_requests": 2}).config.limit_requests == 2
result = subprocess.run([sys.executable, "-I", "-m", "serve_asgi", "--check-config", "--port", "0"], capture_output=True)
assert result.returncode == 0 and b"valid" in result.stdout
