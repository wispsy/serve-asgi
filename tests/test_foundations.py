import asyncio
import unittest

from serve_asgi import Config, Lifespan, LifespanError, load_app
from serve_asgi.demo import app


class ConfigurationTests(unittest.TestCase):
    def test_reject_invalid_budgets(self):
        for field, value in [("port", -1), ("port", True), ("limit_concurrency", 0),
                             ("max_body_bytes", 0), ("max_header_bytes", False),
                             ("timeout_request", float("nan")), ("timeout_shutdown", float("inf")),
                             ("timeout_lifespan", -1), ("lifespan", "guess"), ("host", "")]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                Config(**{field: value})

    def test_load_explicit_callable(self):
        self.assertIs(load_app("serve_asgi.demo:app"), app)
        self.assertIs(load_app(app), app)
        for reference in ("demo", ":app", "serve_asgi:bad.attribute()"):
            with self.assertRaises(ValueError):
                load_app(reference)
        with self.assertRaises(TypeError):
            load_app("serve_asgi:__all__")
        with self.assertRaises(AttributeError):
            load_app("serve_asgi:missing")


class LifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_state_and_shutdown_share_event_loop(self):
        events = []

        async def application(scope, receive, send):
            scope["state"]["loop"] = asyncio.get_running_loop()
            for phase in ("startup", "shutdown"):
                events.append(await receive())
                await send({"type": f"lifespan.{phase}.complete"})

        async with Lifespan(application, Config()) as lifespan:
            self.assertIs(lifespan.state["loop"], asyncio.get_running_loop())
        self.assertEqual([event["type"] for event in events], ["lifespan.startup", "lifespan.shutdown"])

    async def test_unsupported_is_only_optional_in_auto_mode(self):
        async def unsupported(scope, receive, send):
            raise NotImplementedError

        async with Lifespan(unsupported, Config()):
            pass
        with self.assertRaises(LifespanError):
            await Lifespan(unsupported, Config(lifespan="on")).start()

    async def test_explicit_startup_failure_aborts_auto_mode(self):
        async def failed(scope, receive, send):
            await receive()
            await send({"type": "lifespan.startup.failed", "message": "unavailable"})
            await asyncio.Event().wait()

        with self.assertRaisesRegex(LifespanError, "unavailable"):
            await Lifespan(failed, Config()).start()

    async def test_timeout_cancels_application(self):
        stopped = asyncio.Event()

        async def silent(scope, receive, send):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with self.assertRaisesRegex(LifespanError, "timed out"):
            await Lifespan(silent, Config(timeout_lifespan=0.02)).start()
        self.assertTrue(stopped.is_set())

    async def test_cancellation_cleans_up(self):
        entered = asyncio.Event()
        stopped = asyncio.Event()

        async def silent(scope, receive, send):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        task = asyncio.create_task(Lifespan(silent, Config()).start())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(stopped.is_set())

    async def test_off_does_not_invoke_application(self):
        async def forbidden(*args):
            self.fail("lifespan disabled")

        async with Lifespan(forbidden, Config(lifespan="off")):
            pass

    async def test_shutdown_failure_and_protocol_error(self):
        async def failed(scope, receive, send):
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.failed", "message": "cleanup failed"})

        with self.assertRaisesRegex(LifespanError, "cleanup failed"):
            async with Lifespan(failed, Config()):
                pass

        async def invalid(scope, receive, send):
            await send({"type": "http.response.start"})

        with self.assertRaises(LifespanError):
            await Lifespan(invalid, Config()).start()
