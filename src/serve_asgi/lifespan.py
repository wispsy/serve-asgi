"""Bounded ASGI lifespan exchanges in the application's serving event loop."""

import asyncio
import contextlib
import logging

from .config import Config
from .types import ASGIApp, Event

logger = logging.getLogger(__name__)


class LifespanError(RuntimeError):
    """The application failed or violated the lifespan exchange."""


class Lifespan:
    def __init__(self, app: ASGIApp, config: Config) -> None:
        self.app = app
        self.config = config
        self.state: dict = {}
        self._incoming: asyncio.Queue[Event] = asyncio.Queue(maxsize=1)
        self._outgoing: asyncio.Queue[Event] = asyncio.Queue(maxsize=1)
        self._task: asyncio.Task | None = None
        self._phase = "new"
        self._responded = False

    async def _send(self, event: Event) -> None:
        if event.get("type") not in (
            f"lifespan.{self._phase}.complete", f"lifespan.{self._phase}.failed"
        ):
            raise LifespanError("unexpected lifespan event")
        if self._responded or self._outgoing.full():
            raise LifespanError("duplicate lifespan response")
        self._responded = True
        self._outgoing.put_nowait(event)

    async def _exchange(self, phase: str) -> bool:
        self._phase = phase
        self._responded = False
        self._incoming.put_nowait({"type": f"lifespan.{phase}"})
        reply = asyncio.create_task(self._outgoing.get())
        try:
            async with asyncio.timeout(self.config.timeout_lifespan):
                done, _ = await asyncio.wait((reply, self._task), return_when=asyncio.FIRST_COMPLETED)
                if reply not in done:
                    error = self._task.exception()
                    if phase == "startup" and self.config.lifespan == "auto" and not isinstance(error, LifespanError):
                        logger.info("Application does not support ASGI lifespan")
                        return False
                    raise LifespanError(f"application exited during lifespan {phase}") from error
                event = reply.result()
                if event["type"].endswith(".failed"):
                    raise LifespanError(f"lifespan {phase} failed: {event.get('message', '')}")
                if phase == "startup" and self._task.done():
                    raise LifespanError("application exited after lifespan startup")
                if phase == "shutdown":
                    await self._task
                return True
        except TimeoutError as exc:
            raise LifespanError(f"lifespan {phase} timed out") from exc
        finally:
            reply.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reply

    async def start(self) -> None:
        if self._phase != "new":
            raise LifespanError("lifespan can only be started once")
        self._phase = "startup"
        if self.config.lifespan == "off":
            return
        scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": self.state}
        self._task = asyncio.create_task(self.app(scope, self._incoming.get, self._send))
        try:
            if not await self._exchange("startup"):
                await self._cancel()
        except BaseException:
            await self._cancel()
            raise

    async def _cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def stop(self) -> None:
        if self._phase in ("new", "stopped"):
            return
        try:
            if self._task is not None:
                await self._exchange("shutdown")
        finally:
            await self._cancel()
            self._phase = "stopped"

    async def __aenter__(self) -> "Lifespan":
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()
