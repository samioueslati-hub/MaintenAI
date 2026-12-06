"""Client IP resolution that cannot be spoofed with X-Forwarded-For.

X-Forwarded-For is honoured only when the TCP peer is a configured trusted proxy. The
client is then the right-most address in the chain that is not itself a trusted proxy
(left-most entries are client-controlled and are ignored).
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache

from starlette.requests import Request

from app.core.config import get_settings

_UNKNOWN = "0.0.0.0"


@lru_cache
def _trusted_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(n, strict=False) for n in get_settings().trusted_proxies)


def _parse(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in _trusted_networks())


def client_ip(request: Request) -> str:
    peer = _parse(request.client.host) if request.client else None
    if peer is None:
        return _UNKNOWN
    if not _is_trusted(peer):
        return str(peer)
    forwarded = request.headers.get("x-forwarded-for", "")
    for hop in reversed([h for h in forwarded.split(",") if h.strip()]):
        address = _parse(hop)
        if address is None:
            return str(peer)  # malformed chain: fall back to the proxy itself
        if not _is_trusted(address):
            return str(address)
    return str(peer)
