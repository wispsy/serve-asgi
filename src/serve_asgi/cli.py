import argparse
import ssl
from importlib.metadata import version

from .loading import load_app
from .config import Config
from .server import Server
from .listeners import Listener


def main() -> None:
    parser = argparse.ArgumentParser(description="Composable ASGI application serving")
    parser.add_argument("--version", action="version", version=version("serve-asgi"))
    parser.add_argument("--check-app", metavar="MODULE:CALLABLE", help="validate an application import")
    parser.add_argument("app", nargs="?", help="ASGI application as module:callable")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--lifespan", choices=("auto", "on", "off"), default="auto")
    listeners = parser.add_mutually_exclusive_group()
    listeners.add_argument("--unix", metavar="PATH")
    listeners.add_argument("--fd", type=int, help="duplicate an inherited listening socket")
    parser.add_argument("--certfile")
    parser.add_argument("--keyfile")
    parser.add_argument("--trusted-proxy", action="append", default=[], metavar="IP_OR_CIDR")
    args = parser.parse_args()
    if args.check_app:
        try:
            load_app(args.check_app)
        except (ValueError, TypeError, ImportError, AttributeError) as exc:
            parser.error(str(exc))
        print("Application import is valid")
    elif args.app:
        try:
            if bool(args.certfile) != bool(args.keyfile):
                raise ValueError("certfile and keyfile must be supplied together")
            tls = None
            if args.certfile:
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.load_cert_chain(args.certfile, args.keyfile)
            listener = Listener(path=args.unix) if args.unix else Listener(fd=args.fd) if args.fd is not None else None
            server = Server(args.app, Config(host=args.host, port=args.port, lifespan=args.lifespan, trusted_proxies=tuple(args.trusted_proxy)), listener=listener, ssl_context=tls)
        except (ValueError, TypeError, ImportError, AttributeError, OSError) as exc:
            parser.error(str(exc))
        server.run()
    else:
        parser.print_help()
