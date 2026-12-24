"""Keep other websites away from the radio.

The server listens on the loopback interface, but any page open in the same browser can send
requests there. Two checks stop that:

* **Host** must name this server. A malicious site can point its own domain at 127.0.0.1 (DNS
  rebinding) and would then count as same-origin; its requests still carry its domain here.
* **Origin** must be the page we served, for every WebSocket and every request that isn't a
  plain read. Browsers always send it on WebSockets and scripts cannot forge it.

This is not authentication: any *program* on this machine (or on the network, when bound to a
public address) can still connect.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

__all__ = ["LOOPBACK_HOSTS", "LocalOnlyMiddleware", "host_name", "is_loopback"]

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (
        b"content-security-policy",
        # Svelte sets style attributes; scripts are only ever our own files.
        b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        b"object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
]


def host_name(authority: str) -> str | None:
    """Host part of a ``host[:port]`` value, lower-case, or ``None`` if malformed."""
    if not authority or any(c in authority for c in "/\\@?# \t,"):
        return None
    try:
        parts = urlsplit(f"//{authority}")
        parts.port  # noqa: B018 - raises ValueError if it isn't a number
        return parts.hostname
    except ValueError:
        return None


def is_loopback(host: str) -> bool:
    """Whether binding to ``host`` keeps the server private to this machine."""
    return host in LOOPBACK_HOSTS


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


class LocalOnlyMiddleware:
    """Refuse requests whose Host or Origin isn't this server; add security headers.

    Args:
        app: The application to protect.
        bind_host: Address the server listens on. For a wildcard address (``0.0.0.0``) any
            literal IP address is accepted as Host: rebinding needs a domain name.
        extra_hosts: More names to accept, e.g. this machine's name on the LAN.
    """

    def __init__(
        self, app: ASGIApp, bind_host: str = "127.0.0.1", extra_hosts: Iterable[str] = ()
    ) -> None:
        self.app = app
        self.any_ip = bind_host in ("0.0.0.0", "::")
        self.hosts = LOOPBACK_HOSTS | {bind_host.lower()} | {h.lower() for h in extra_hosts}

    def refusal(self, scope: Scope) -> str | None:
        """Why the request must be refused, or ``None``."""
        headers: list[tuple[bytes, bytes]] = scope["headers"]
        hosts = [v.decode("latin-1") for k, v in headers if k == b"host"]
        origins = [v.decode("latin-1") for k, v in headers if k == b"origin"]
        name = host_name(hosts[0]) if len(hosts) == 1 else None
        if name is None or not (name in self.hosts or (self.any_ip and _is_ip(name))):
            return "unknown Host"
        if scope["type"] == "http" and scope["method"] in ("GET", "HEAD"):
            return None
        if len(origins) != 1:
            return "missing Origin"
        scheme, _, authority = origins[0].partition("://")
        if scheme not in ("http", "https") or authority.lower() != hosts[0].lower():
            return "cross-origin request"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        reason = self.refusal(scope)
        if scope["type"] == "websocket":
            if reason is not None:
                await receive()  # websocket.connect
                await send({"type": "websocket.close", "code": 1008, "reason": reason})
                return
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *_HEADERS]
            await send(message)

        if reason is not None:
            await send_with_headers(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")],
                }
            )
            await send({"type": "http.response.body", "body": f"Refused: {reason}".encode()})
            return
        await self.app(scope, receive, send_with_headers)
