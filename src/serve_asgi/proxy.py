"""A deliberately small, explicit trusted reverse proxy header profile."""

from ipaddress import ip_address, ip_network

from .http import HTTPError


def trusted(address, networks):
    if address is None:
        return "unix" in networks
    try:
        address = ip_address(address)
    except ValueError:
        return False
    return any(address in ip_network(network, strict=False) for network in networks if network != "unix")


def apply_proxy(scope, networks):
    peer = scope["client"]
    if not trusted(peer[0] if peer else None, networks):
        return
    fields = scope["headers"]
    forwarded = [value for name, value in fields if name == b"x-forwarded-for"]
    proto = [value for name, value in fields if name == b"x-forwarded-proto"]
    if len(forwarded) > 1 or len(proto) > 1 or proto and proto[0] not in (b"http", b"https"):
        raise HTTPError(400)
    if forwarded:
        try:
            chain = [str(ip_address(item.strip().decode("ascii"))) for item in forwarded[0].split(b",")]
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPError(400) from exc
        for address in reversed(chain):
            if not trusted(address, networks):
                break
        scope["client"] = (address, 0)
    if proto:
        scope["scheme"] = proto[0].decode("ascii")
