"""Strict operator configuration: defaults, explicit TOML, explicit overrides."""

from dataclasses import dataclass, field, fields
from pathlib import Path
import tomllib

from .config import Config
from .listeners import Listener


@dataclass(frozen=True, slots=True)
class Settings:
    config: Config = field(default_factory=Config)
    app: str | None = None
    unix: str | None = None
    fd: int | None = None
    certfile: str | None = field(default=None, repr=False)
    keyfile: str | None = field(default=None, repr=False)
    log_format: str = "text"
    log_level: str = "INFO"

    def __post_init__(self):
        if not isinstance(self.config, Config):
            raise ValueError("config must be a Config")
        for name in ("app", "unix", "certfile", "keyfile"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value or "\x00" in value):
                raise ValueError(f"{name} must be a nonempty string")
        if self.app is not None:
            parts = self.app.split(":")
            if len(parts) != 2 or any(not part or any(not segment.isidentifier() for segment in part.split(".")) for part in parts):
                raise ValueError("app must be a module:callable reference")
        if self.fd is not None and (type(self.fd) is not int or self.fd < 0):
            raise ValueError("fd must be a nonnegative integer")
        if self.unix is not None and self.fd is not None:
            raise ValueError("unix and fd are mutually exclusive")
        if bool(self.certfile) != bool(self.keyfile):
            raise ValueError("certfile and keyfile must be supplied together")
        if self.log_format not in ("text", "json"):
            raise ValueError("log_format must be text or json")
        if self.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("invalid log_level")

    def listener(self):
        return Listener(path=self.unix) if self.unix else Listener(fd=self.fd) if self.fd is not None else None


def load_settings(path: str | Path | None = None, *, overrides: dict | None = None) -> Settings:
    """Load only [server]; do not expand environment variables or load secrets."""
    values = {}
    if path is not None:
        try:
            with open(path, "rb") as source:
                document = tomllib.load(source)
        except (OSError, ValueError):
            raise ValueError("unable to read server configuration") from None
        if set(document) != {"server"} or not isinstance(document["server"], dict):
            raise ValueError("configuration must contain only a server table")
        values.update(document["server"])
    values.update(overrides or {})
    config_names = {f.name for f in fields(Config)}
    setting_names = {f.name for f in fields(Settings)} - {"config"}
    if values.keys() - config_names - setting_names:
        raise ValueError("unknown server configuration field")
    if "trusted_proxies" in values:
        proxies = values["trusted_proxies"]
        if not isinstance(proxies, (list, tuple)) or any(not isinstance(p, str) for p in proxies):
            raise ValueError("trusted_proxies must be an array of strings")
        values["trusted_proxies"] = tuple(proxies)
    # File paths resolve beside the TOML; explicit override paths resolve from cwd.
    for name in ("unix", "certfile", "keyfile"):
        if path is not None and name in values and name not in (overrides or {}) and isinstance(values[name], str) and values[name]:
            values[name] = str(Path(path).absolute().parent / values[name])
    return Settings(Config(**{k: v for k, v in values.items() if k in config_names}),
                    **{k: v for k, v in values.items() if k in setting_names})
