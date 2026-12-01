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
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 3)
        assert response.startswith(b"HTTP/1.1 200") and response.endswith(b"Hello from serve-asgi!\n")
        writer.close()
        await writer.wait_closed()
    finally:
        server.shutdown()
        await asyncio.wait_for(task, 3)
asyncio.run(smoke())
