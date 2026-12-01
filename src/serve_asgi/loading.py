"""Load explicit module:callable references without guessing factories."""

from importlib import import_module

from .types import ASGIApp


def load_app(reference: str | ASGIApp) -> ASGIApp:
    if callable(reference):
        return reference
    if not isinstance(reference, str) or reference.count(":") != 1:
        raise ValueError("application must be a callable or module:attribute reference")
    module, attribute = reference.split(":")
    if not module or not attribute or any(not part.isidentifier() for part in attribute.split(".")):
        raise ValueError("application must use module:attribute syntax")
    target = import_module(module)
    for part in attribute.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError("application reference must resolve to a callable")
    return target
