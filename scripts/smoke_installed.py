import asyncio
import serve_asgi
from serve_asgi.demo import app
assert "site-packages" in serve_asgi.__file__
assert serve_asgi.load_app("serve_asgi.demo:app") is app
async def smoke():
    async with serve_asgi.Lifespan(app, serve_asgi.Config(lifespan="on")):
        pass
asyncio.run(smoke())
