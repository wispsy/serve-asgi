import argparse
from importlib.metadata import version

from .loading import load_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Composable ASGI application serving")
    parser.add_argument("--version", action="version", version=version("serve-asgi"))
    parser.add_argument("--check-app", metavar="MODULE:CALLABLE", help="validate an application import")
    args = parser.parse_args()
    if args.check_app:
        try:
            load_app(args.check_app)
        except (ValueError, TypeError, ImportError, AttributeError) as exc:
            parser.error(str(exc))
        print("Application import is valid")
    else:
        parser.print_help()
