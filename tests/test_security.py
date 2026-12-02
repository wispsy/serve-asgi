from pathlib import Path
import runpy
import unittest

PROFILE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/security_profile.py"))


class SecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_frozen_http_corpus_and_seeded_mutations(self):
        result = await PROFILE["http_security"](1729, 24)
        self.assertEqual(result["direct_rejections"], 42)

    async def test_seeded_websocket_rejection_never_delivers_a_message(self):
        result = await PROFILE["websocket_security"](1729, 24)
        self.assertEqual(result, {"malformed_frames": 24, "application_messages": 0})

    async def test_response_splitting_fails_before_wire_output(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"x-test", b"value\r\nset-cookie: injected")]})
        with self.assertLogs("serve_asgi.server", level="ERROR"):
            async with PROFILE["target"](app) as (server, _):
                response = await PROFILE["exchange"](server.address[:2], b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n")
        self.assertTrue(response.startswith(b"HTTP/1.1 500"))
        self.assertNotIn(b"injected", response)
