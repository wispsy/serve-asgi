import argparse
from importlib.metadata import version

from .loading import load_app
from .config import Config
from .server import Server


def main() -> None:
    parser = argparse.ArgumentParser(description="Composable ASGI application serving")
    parser.add_argument("--version", action="version", version=version("serve-asgi"))
    parser.add_argument("--check-app", metavar="MODULE:CALLABLE", help="validate an application import")
    parser.add_argument("app", nargs="?", help="ASGI application as module:callable")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--lifespan", choices=("auto", "on", "off"), default="auto")
    args = parser.parse_args()
    if args.check_app:
        try:
            load_app(args.check_app)
        except (ValueError, TypeError, ImportError, AttributeError) as exc:
            parser.error(str(exc))
        print("Application import is valid")
    elif args.app:
        try:
            server = Server(args.app, Config(host=args.host, port=args.port, lifespan=args.lifespan))
        except (ValueError, TypeError, ImportError, AttributeError) as exc:
            parser.error(str(exc))
        server.run()
    else:
        parser.print_help()
