"""Real-client interoperability against this server and the pinned reference."""

import asyncio
from importlib.metadata import version
import json

import uvicorn
from websockets.asyncio.client import connect

from serve_asgi import Config, Server
from serve_asgi.demo import app


async def exercise(backend):
    if backend == "serve-asgi":
        server = Server(app, Config(port=0, lifespan="on"))
        task = asyncio.create_task(server.serve())
        await asyncio.wait_for(server.started.wait(), 5)
        address = server.address[:2]
    else:
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="on", ws="websockets-sansio", log_level="critical"))
        task = asyncio.create_task(server.serve())
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(0.01)
        address = server.servers[0].sockets[0].getsockname()[:2]
    try:
        async with connect(f"ws://{address[0]}:{address[1]}/echo", compression=None) as client:
            for value in ("hello ☃", b"\0\xff" * 100, "", b"x" * 131072):
                await client.send(value)
                assert await client.recv() == value
            await (await client.ping(b"profile"))
            await client.close(1000, "profile complete")
            assert client.close_code == 1000
        return {"messages": 4, "ping": "pong", "close": 1000}
    finally:
        if backend == "serve-asgi":
            server.shutdown()
        else:
            server.should_exit = True
        await asyncio.wait_for(task, 5)


async def main():
    own, reference = await exercise("serve-asgi"), await exercise("uvicorn")
    assert own == reference
    print(json.dumps({"client": "websockets " + version("websockets"), "reference": "uvicorn " + version("uvicorn"), "matching": own}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
