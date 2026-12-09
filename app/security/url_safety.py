"""Allow only public web addresses. Block local and internal network addresses, also after redirects.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({None, 80, 443})
MAX_URL_LENGTH = 2000

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.internal",
        "instance-data",
    }
)

BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".home.arpa",
)

# Explicit cloud metadata / special-purpose IPs that must always be rejected
# even if ipaddress flags vary across platforms.
BLOCKED_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),  # AWS/GCP/Azure IMDS
        ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud metadata
        ipaddress.ip_address("fd00:ec2::254"),  # AWS IPv6 IMDS
    }
)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class UnsafeUrl(ValueError):
    """The link is not allowed. The message is safe to show to the user."""


# Alias for callers/tests using UnsafeUrlError.
UnsafeUrlError = UnsafeUrl


def _is_disallowed_ip(ip: IPAddress) -> bool:
    """Return True if *ip* is in any non-public, special, or metadata range."""
    if ip in BLOCKED_IPS:
        return True

    if isinstance(ip, ipaddress.IPv6Address):
        # Unwrap IPv4-mapped, 6to4, and Teredo addresses so ::ffff:127.0.0.1 etc.
        # cannot bypass IPv4 range checks.
        if ip.ipv4_mapped is not None and _is_disallowed_ip(ip.ipv4_mapped):
            return True
        if ip.sixtofour is not None and _is_disallowed_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            client, server = ip.teredo
            if _is_disallowed_ip(client) or _is_disallowed_ip(server):
                return True

    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def is_public_ip(ip: str) -> bool:
    """Return True if *ip* is a public, routable IPv4 or IPv6 address."""
    addr = ipaddress.ip_address(ip)
    return not _is_disallowed_ip(addr)


def _check_hostname(hostname: str) -> str:
    """Normalize and validate a hostname against local/internal blocklists."""
    normalized = hostname.rstrip(".").lower()
    if not normalized:
        raise UnsafeUrl("URL hostname is empty.")

    if normalized in BLOCKED_HOSTNAMES:
        raise UnsafeUrl(f"Blocked hostname: {hostname!r}")

    for suffix in BLOCKED_HOST_SUFFIXES:
        if normalized.endswith(suffix):
            raise UnsafeUrl(f"Blocked internal/local hostname suffix: {hostname!r}")

    return normalized


def _resolve_and_validate_host(hostname: str, port: int) -> list[str]:
    """Resolve *hostname* via DNS and verify every returned IP is public."""
    # If hostname is already a literal IP (standard form), check it directly first.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            raise UnsafeUrl(f"Blocked non-public IP address: {literal_ip}")
        return [str(literal_ip)]

    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise UnsafeUrl(f"Could not resolve hostname {hostname!r}: {exc}") from exc

    if not addr_info:
        raise UnsafeUrl(f"No DNS records found for hostname {hostname!r}")

    resolved_ips: list[str] = []
    for _family, _socktype, _proto, _canonname, sockaddr in addr_info:
        ip_str = sockaddr[0]
        if not isinstance(ip_str, str):
            raise UnsafeUrl(f"Invalid resolved IP address {ip_str!r}")
        # Strip IPv6 scope ID if present (e.g. fe80::1%eth0).
        ip_str_clean = ip_str.split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str_clean)
        except ValueError as exc:
            raise UnsafeUrl(f"Invalid resolved IP address {ip_str!r}") from exc

        if _is_disallowed_ip(ip_obj):
            raise UnsafeUrl(
                f"Hostname {hostname!r} resolved to disallowed IP address {ip_obj}"
            )
        if ip_str_clean not in resolved_ips:
            resolved_ips.append(ip_str_clean)

    return resolved_ips


def validate_url_and_resolve(
    url: str, *, resolve_dns: bool = True
) -> tuple[str, list[str]]:
    """Validate *url* for SSRF safety and return ``(cleaned_url, resolved_ips)``.

    Raises ``UnsafeUrl`` if the URL uses a disallowed scheme, contains
    embedded credentials, targets a local/internal/metadata host, or resolves
    to any non-public IPv4/IPv6 address.
    """
    if not isinstance(url, str):
        raise UnsafeUrl("URL must be a string.")

    cleaned = url.strip()
    if not cleaned:
        raise UnsafeUrl("URL must not be empty.")

    # Reject control characters, whitespace, and backslashes to prevent parser differentials.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        raise UnsafeUrl("URL contains invalid whitespace or control characters.")
    if "\\" in cleaned:
        raise UnsafeUrl("URL contains disallowed backslash characters.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeUrl(f"Disallowed URL scheme: {parsed.scheme!r}")

    if not parsed.netloc:
        raise UnsafeUrl("URL is missing a network location (host).")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise UnsafeUrl("Embedded credentials in URL are not allowed.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrl(f"Invalid URL port: {exc}") from exc

    effective_port = port if port is not None else (443 if scheme == "https" else 80)

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeUrl("URL is missing a valid hostname.")

    normalized_host = _check_hostname(hostname)

    if resolve_dns:
        resolved_ips = _resolve_and_validate_host(normalized_host, effective_port)
    else:
        # Even without DNS resolution, reject literal disallowed IPs.
        try:
            literal_ip = ipaddress.ip_address(normalized_host)
        except ValueError:
            resolved_ips = []
        else:
            if _is_disallowed_ip(literal_ip):
                raise UnsafeUrl(f"Blocked non-public IP address: {literal_ip}")
            resolved_ips = [str(literal_ip)]

    return cleaned, resolved_ips


def validate_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate *url* against SSRF rules and return the validated URL string."""
    cleaned, _ = validate_url_and_resolve(url, resolve_dns=resolve_dns)
    return cleaned


def validate_redirect(
    current_url: str, location: str, *, resolve_dns: bool = True
) -> str:
    """Resolve a redirect *location* relative to *current_url* and validate it."""
    if not isinstance(location, str) or not location.strip():
        raise UnsafeUrl("Redirect location must be a non-empty string.")
    target_url = urljoin(current_url, location.strip())
    return validate_url(target_url, resolve_dns=resolve_dns)


def is_safe_url(url: str, *, resolve_dns: bool = True) -> bool:
    """Return True if *url* passes SSRF validation, False otherwise."""
    try:
        validate_url(url, resolve_dns=resolve_dns)
    except UnsafeUrl:
        return False
    return True


async def check_url(url: str) -> str:
    """Async SSRF check used by ``web_fetch.py``; return the cleaned URL or raise ``UnsafeUrl``."""
    if not isinstance(url, str):
        raise UnsafeUrl("URL must be a string.")
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrl("the link is too long")

    cleaned = await asyncio.to_thread(validate_url, url)
    parts = urlsplit(cleaned)
    if parts.port not in ALLOWED_PORTS:
        raise UnsafeUrl("only the normal web ports are allowed")
    return parts.geturl()


def normalize_url(url: str) -> str:
    """Make two spellings of the same link compare equal."""
    parts = urlsplit(url.strip())
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, "")
    )
