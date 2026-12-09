import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {None, 80, 443}
MAX_URL_LENGTH = 2000


class UnsafeUrl(Exception):
    """The link is not allowed. The message is safe to show to the user."""


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


async def _resolve(host: str) -> list[str]:
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        return []
    return list({str(info[4][0]) for info in infos})


async def check_url(url: str) -> str:
    """Return the cleaned URL, or raise UnsafeUrl."""
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrl("the link is too long")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeUrl("only http and https links are allowed")
    if parts.username or parts.password:
        raise UnsafeUrl("links with a username or password are not allowed")
    host = parts.hostname
    if not host:
        raise UnsafeUrl("the link has no website name")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeUrl("the link has a bad port") from None
    if port not in ALLOWED_PORTS:
        raise UnsafeUrl("only the normal web ports are allowed")

    addresses = await _resolve(host)
    if not addresses:
        raise UnsafeUrl("I could not find that website")
    if not all(is_public_ip(ip) for ip in addresses):
        raise UnsafeUrl("that address is not a public website")
    return parts.geturl()


def normalize_url(url: str) -> str:
    """Make two spellings of the same link compare equal."""
    parts = urlsplit(url.strip())
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, "")
    )
