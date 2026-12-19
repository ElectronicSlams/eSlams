"""Validate the operator-selected HTTP agent before sending an observation."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

Address = ipaddress.IPv4Address | ipaddress.IPv6Address


class AgentURL(str):
    """A validated agent destination requiring the direct agent transport."""


def check_bearer(token: str | None) -> None:
    if token is not None and (
        not isinstance(token, str) or not token or not token.isascii()
        or any(not 33 <= ord(char) <= 126 for char in token)
    ):
        raise ValueError("agent bearer token must contain printable ASCII without whitespace")


def _public(address: Address) -> bool:
    return (
        address.is_global and not address.is_multicast and not address.is_reserved
        and not address.is_loopback and not address.is_link_local and not address.is_unspecified
        and not (isinstance(address, ipaddress.IPv6Address) and address.is_site_local)
    )


def _literal(host: str) -> Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def agent_url(value: str) -> AgentURL:
    if not isinstance(value, str) or not value or any(
        char.isspace() or not char.isprintable() for char in value
    ):
        raise ValueError("invalid HTTP agent URL")
    try:
        parts = urlsplit(value)
        url = httpx.URL(value)
        port = parts.port
    except (ValueError, httpx.InvalidURL):
        raise ValueError("invalid HTTP agent URL") from None
    if (
        url.scheme not in {"https", "http"} or not url.host or not parts.netloc.isascii()
        or url.host != parts.hostname or "@" in parts.netloc or "#" in value
        or "%" in parts.netloc or "\\" in parts.netloc or port == 0
    ):
        raise ValueError("HTTP agents require an absolute URL without userinfo or fragments")
    address = _literal(url.host)
    local = url.host == "localhost" or (address is not None and address.is_loopback)
    if not local:
        if url.scheme != "https":
            raise ValueError("remote HTTP agents require HTTPS")
        if address is not None and not _public(address):
            raise ValueError("remote HTTP agents require a public address")
    return AgentURL(value)


async def _destination(host: str, port: int) -> Address:
    if host == "localhost":
        return ipaddress.ip_address("127.0.0.1")
    literal = _literal(host)
    if literal is not None:
        return literal
    records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or not all(_public(address) for address in addresses):
        raise httpx.ConnectError("remote HTTP agents require a public address")
    return min(addresses, key=lambda address: address.version)


class AgentTransport(httpx.AsyncHTTPTransport):
    """Connect to one checked address while retaining HTTP and TLS host identity."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        original = request.url
        host = original.raw_host.decode("ascii")
        port = original.port or (443 if original.scheme == "https" else 80)
        address = await _destination(host, port)
        # HTTPX has set Host from the original URL. Certificate validation must
        # likewise use that hostname even though the connection uses a literal.
        request.extensions["sni_hostname"] = host
        request.url = original.copy_with(host=str(address))
        try:
            return await super().handle_async_request(request)
        finally:
            request.url = original
