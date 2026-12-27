"""The visitor's address behind a reverse proxy.

Behind a proxy every request comes from the proxy's address. The proxy names
the visitor's in X-Forwarded-For, but so can any visitor who reaches Calavera
directly. So the header counts only from the addresses in
CALAVERA_TRUSTED_PROXIES (none by default). The address is used for one
thing: the limit on wrong passwords (auth.py). It is not stored.
"""
from __future__ import annotations

import ipaddress

from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from .auth import log

# How many proxies that are not trusted the log names. Anyone can send the
# header, so without a limit anyone could fill the log.
HINTS = 5


def client_key(host: str | None) -> str:
    """Whose wrong passwords count together: an IPv4 address, or an IPv6
    network of 64 bits, as one device has as many addresses in its network as
    it likes. Everything that is no address counts as one client."""
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return "unknown"
    if address.version == 6:
        if not address.ipv4_mapped:
            return str(ipaddress.ip_network((int(address), 64), strict=False))
        address = address.ipv4_mapped
    return str(address)


class ProxyHeaders:
    """Puts the visitor's address and scheme in place of a trusted proxy's.
    The proxies are read from the right: what a visitor put into the header
    is on the left of what the first proxy added."""

    def __init__(self, app: ASGIApp, trusted: tuple[str, ...]) -> None:
        self._networks = [ipaddress.ip_network(t) for t in trusted]
        self._app = ProxyHeadersMiddleware(app, trusted_hosts=[str(n) for n in self._networks])
        self._named: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and len(self._named) < HINTS:
            self._hint(scope)
        await self._app(scope, receive, send)

    def _hint(self, scope: Scope) -> None:
        peer = scope["client"][0] if scope.get("client") else ""
        if peer in self._named or not any(name == b"x-forwarded-for" for name, _ in scope["headers"]):
            return
        try:
            address = ipaddress.ip_address(peer)
        except ValueError:
            return
        if any(address in network for network in self._networks):
            return
        self._named.add(peer)
        log(f"{peer} sends X-Forwarded-For but is not in TRUSTED_PROXIES. If that is your reverse proxy, add it: "
            "until then everyone behind it shares one limit on wrong passwords.")
