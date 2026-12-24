"""Requests to addresses that people type or that a web page names.

Our server sits next to things the public must never reach: its own ports, the
hosting provider's metadata address, a private network. So a connection made
through here may only go to a public internet address. The check happens on the
address actually connected to, after the name is looked up, so neither a name
that points inside nor a redirect gets around it.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpcore
import httpx

from config import get_settings


class PrivateAddress(httpcore.ConnectError):
    """The address is not on the public internet."""


# Public by the letter of the law, but they carry or hide a private address.
_WRAPPERS = tuple(
    ipaddress.ip_network(net)
    for net in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")
)


def is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(str(ip.ipv4_mapped))
        if any(ip in net for net in _WRAPPERS):
            return False
    return ip.is_global and not ip.is_multicast


async def public_ips(host: str, port: int) -> list[str]:
    """The addresses behind a name. Raises PrivateAddress when any of them is
    not public, so a name cannot mix an outside address with an inside one."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except (socket.gaierror, UnicodeError) as exc:
        raise httpcore.ConnectError(f"{host} could not be found") from exc
    ips = list(dict.fromkeys(str(entry[4][0]) for entry in found))
    if not ips or not all(is_public_ip(ip) for ip in ips):
        raise PrivateAddress("This address is not on the public internet")
    return ips


class _PublicOnly(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        error: Exception | None = None
        # Connect to the address that was checked, never look the name up again.
        for ip in await public_ips(host, port):
            try:
                return await self._inner.connect_tcp(
                    ip, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        raise error or httpcore.ConnectError(f"{host} could not be reached")

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise PrivateAddress("This address is not on the public internet")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def public_client(**options) -> httpx.AsyncClient:
    """An httpx client that can only reach the public internet."""
    transport = httpx.AsyncHTTPTransport()
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=httpx.create_ssl_context(),
        max_connections=20,
        max_keepalive_connections=5,
        keepalive_expiry=5.0,
        network_backend=_PublicOnly(),
    )
    return httpx.AsyncClient(transport=transport, trust_env=False, **options)


def allows_private() -> bool:
    """True only on a copy of the app someone runs for themselves, where
    localhost is their own computer."""
    return get_settings().allow_private_model_addresses


async def check_model_address(url: str | None) -> str | None:
    """What is wrong with a model address someone typed, in plain words, or
    None when our server may call it."""
    host = port = None
    try:
        parts = urlsplit((url or "").strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        parts = None
    if parts is None or not host or parts.scheme not in ("http", "https"):
        return "Enter a full address, for example https://models.example.com/v1"
    if allows_private():
        return None
    if parts.username or parts.password:
        return "Take the name and password out of the address and use the key box instead."
    problem = (
        "Our server cannot reach a model on your own computer or network. "
        "Use an address that starts with https:// and is open on the internet."
    )
    if parts.scheme != "https":
        return problem
    try:
        await public_ips(host, port or 443)
    except PrivateAddress:
        return problem
    except httpcore.ConnectError:
        return f"We could not find {host}. Check the address."
    return None
