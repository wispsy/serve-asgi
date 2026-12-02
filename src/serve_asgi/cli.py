import argparse
from dataclasses import fields
import logging
import ssl
from importlib.metadata import version

from .loading import load_app
from .config import Config
from .diagnostics import JsonFormatter
from .settings import load_settings
from .server import Server


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise echoes rejected argument values, including secrets.
        super().error("invalid command line or configuration; use --help")


def main() -> None:
    parser = Parser(description="Composable ASGI application serving")
    parser.add_argument("--version", action="version", version=version("serve-asgi"))
    parser.add_argument("--config", metavar="PATH", help="explicit TOML configuration")
    parser.add_argument("--check-config", action="store_true", help="validate configuration without binding or importing")
    parser.add_argument("--check-app", metavar="MODULE:CALLABLE", help="validate an application import")
    parser.add_argument("app", nargs="?", default=argparse.SUPPRESS, help="ASGI application as module:callable")
    defaults = Config()
    for field in fields(Config):
        name = field.name
        option = "--" + name.replace("_", "-")
        kwargs = {"default": argparse.SUPPRESS}
        if name == "trusted_proxies":
            parser.add_argument("--trusted-proxy", dest=name, action="append", **kwargs)
        elif name == "lifespan":
            parser.add_argument(option, choices=("auto", "on", "off"), **kwargs)
        else:
            parser.add_argument(option, type=type(getattr(defaults, name)), **kwargs)
    listeners = parser.add_mutually_exclusive_group()
    listeners.add_argument("--unix", default=argparse.SUPPRESS, metavar="PATH")
    listeners.add_argument("--fd", type=int, default=argparse.SUPPRESS)
    for name in ("certfile", "keyfile", "log_format", "log_level"):
        parser.add_argument("--" + name.replace("_", "-"), default=argparse.SUPPRESS)
    args = vars(parser.parse_args())
    path = args.pop("config")
    check_config = args.pop("check_config")
    check_app = args.pop("check_app")
    try:
        settings = load_settings(path, overrides=args)
        if check_config:
            print("Server configuration is valid")
            return
        if check_app:
            load_app(check_app)
            print("Application import is valid")
            return
        if settings.app is None:
            parser.print_help()
            return
        tls = None
        if settings.certfile:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(settings.certfile, settings.keyfile)
        server = Server(settings.app, settings.config, listener=settings.listener(), ssl_context=tls)
    except (ValueError, TypeError, ImportError, AttributeError, OSError) as exc:
        # Import, parser and TLS errors can contain source text or credential paths.
        parser.error(f"invalid server configuration or application ({type(exc).__name__})")
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if settings.log_format == "json" else logging.Formatter("%(levelname)s %(message)s"))
    logger = logging.getLogger("serve_asgi")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(settings.log_level)
    try:
        server.run()
    except Exception:
        parser.exit(1, "Serving failed; inspect lifecycle and application health diagnostics\n")
