import asyncio
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from serve_asgi import Server, Config, load_settings
from serve_asgi.cli import main
from serve_asgi.diagnostics import JsonFormatter


class SettingsTests(unittest.TestCase):
    def test_file_precedence_paths_and_cli(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'serve.toml'
            path.write_text('[server]\napp="serve_asgi.demo:app"\nport=9000\nlimit_requests=7\ntrusted_proxies=["127.0.0.1"]\ncertfile="cert.pem"\nkeyfile="key.pem"\n')
            settings = load_settings(path, overrides={'port': 0, 'timeout_body': 1.5})
            self.assertEqual(settings.config.port, 0)
            self.assertEqual(settings.config.limit_requests, 7)
            self.assertEqual(settings.config.trusted_proxies, ('127.0.0.1',))
            self.assertEqual(settings.keyfile, str(Path(root) / 'key.pem'))
            self.assertNotIn('key.pem', repr(settings))
            path.write_text('[server]\napp="serve_asgi.demo:app"\nport=9000\nlimit_requests=7\n')
            with patch('sys.argv', ['serve-asgi', '--config', str(path), '--port', '0', '--timeout-body', '1.5']), patch('serve_asgi.cli.Server') as server:
                main()
                config = server.call_args.args[1]
                self.assertEqual((config.port, config.limit_requests, config.timeout_body), (0, 7, 1.5))
                server.return_value.run.assert_called_once()

    def test_reject_unknown_types_bounds_and_listener_conflicts(self):
        bad = [{'port': True}, {'timeout_body': float('nan')}, {'password': 'private'},
               {'trusted_proxies': '127.0.0.1'}, {'trusted_proxies': ['private']},
               {'unix': '/tmp/sock', 'fd': 3}, {'keyfile': 'private'}, {'fd': True},
               {'max_ws_queue': 0}, {'log_level': 3}, {'app': 1}]
        for values in bad:
            with self.subTest(values=values), self.assertRaises(ValueError) as error:
                load_settings(overrides=values)
            self.assertNotIn('private', str(error.exception))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'bad.toml'
            for text in ('[other]\nx=1', '[server]\npassword="private"', '[server]\nport="private', '[server]\nport=false'):
                path.write_text(text)
                with self.assertRaises(ValueError) as error:
                    load_settings(path)
                self.assertNotIn('private', str(error.exception))

    def test_check_config_does_not_import_bind_or_expose_rejected_values(self):
        with patch('sys.argv', ['serve-asgi', '--check-config', 'missing.application:app']), patch('serve_asgi.cli.Server') as server, contextlib.redirect_stdout(io.StringIO()) as out:
            main()
            server.assert_not_called()
            self.assertIn('valid', out.getvalue())
        for args in (['--port', 'private'], ['--check-config', '--trusted-proxy', 'private']):
            with patch('sys.argv', ['serve-asgi', *args]), contextlib.redirect_stderr(io.StringIO()) as out, self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            self.assertNotIn('private', out.getvalue())


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_request_redacts_exception_and_keeps_correlation(self):
        async def app(scope, receive, send):
            raise RuntimeError('private credential')
        server = Server(app, Config(port=0, lifespan='off'))
        task = asyncio.create_task(server.serve())
        writer = None
        try:
            await asyncio.wait_for(server.started.wait(), 3)
            with self.assertLogs('serve_asgi.server', level='ERROR') as records:
                reader, writer = await asyncio.open_connection(*server.address[:2])
                writer.write(b'GET /secret HTTP/1.1\r\nHost: localhost\r\nAuthorization: private\r\nConnection: close\r\n\r\n')
                await writer.drain()
                self.assertTrue((await asyncio.wait_for(reader.read(), 3)).startswith(b'HTTP/1.1 500'))
            record = records.records[0]
            record.token = 'private credential'
            data = json.loads(JsonFormatter().format(record))
            self.assertTrue(data['request_id'])
            self.assertTrue(data['connection_id'])
            self.assertNotIn('private', repr(records.output) + repr(data))
            self.assertNotIn('/secret', repr(data))
            self.assertIsNone(record.exc_info)
        finally:
            if writer:
                writer.close()
                await writer.wait_closed()
            server.shutdown()
            await asyncio.wait_for(task, 3)
