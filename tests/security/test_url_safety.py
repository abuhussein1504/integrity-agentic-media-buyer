"""Internal and local addresses are blocked.
"""

from __future__ import annotations

import asyncio
import socket
from unittest.mock import patch

import pytest

from app.security.url_safety import (
    UnsafeUrl,
    UnsafeUrlError,
    check_url,
    is_public_ip,
    is_safe_url,
    validate_redirect,
    validate_url,
    validate_url_and_resolve,
)


def _fake_addrinfo(*ips: str, family: int = socket.AF_INET):
    """Build a mock socket.getaddrinfo return list for the given IP strings."""
    results = []
    for ip in ips:
        af = socket.AF_INET6 if ":" in ip else family
        sockaddr = (ip, 443, 0, 0) if af == socket.AF_INET6 else (ip, 443)
        results.append((af, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
    return results


class TestValidPublicUrls:
    def test_valid_https_and_http_public_domains(self) -> None:
        with patch(
            "app.security.url_safety.socket.getaddrinfo",
            return_value=_fake_addrinfo("93.184.216.34"),
        ):
            url, ips = validate_url_and_resolve("https://example.com/path?q=1")
            assert url == "https://example.com/path?q=1"
            assert ips == ["93.184.216.34"]
            assert validate_url("http://example.com:8080/docs") == "http://example.com:8080/docs"
            assert is_safe_url("https://example.com") is True

    def test_valid_public_ipv4_and_ipv6_literals(self) -> None:
        assert validate_url("https://93.184.216.34/page") == "https://93.184.216.34/page"
        assert (
            validate_url("https://[2606:2800:220:1:248:1893:25c8:1946]/")
            == "https://[2606:2800:220:1:248:1893:25c8:1946]/"
        )


class TestBlockedSchemesAndSyntax:
    @pytest.mark.parametrize(
        "url",
        [
            "file:///etc/passwd",
            "ftp://example.com/file.txt",
            "gopher://127.0.0.1:6379/_INFO",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "ws://example.com/socket",
            "example.com/no-scheme",
            "",
            "   ",
        ],
    )
    def test_disallowed_schemes_and_empty(self, url: str) -> None:
        with pytest.raises(UnsafeUrlError):
            validate_url(url)
        assert is_safe_url(url) is False

    @pytest.mark.parametrize(
        "url",
        [
            "https:///path-only",
            "http://",
            "https://user:pass@example.com/",
            "https://token@example.com/",
            "https://example.com@127.0.0.1/",
            "https://example.com\\@127.0.0.1/",
            "https://example.com/\nHost:evil",
            "https://example.com:99999/",
        ],
    )
    def test_invalid_host_credentials_or_control_chars(self, url: str) -> None:
        with pytest.raises(UnsafeUrlError):
            validate_url(url)


class TestBlockedLocalAndMetadataHosts:
    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost/",
            "http://LOCALHOST:8000/admin",
            "http://localhost./",
            "http://api.localhost/",
            "http://printer.local/",
            "http://service.internal/",
            "http://service.internal./",
            "http://db.localdomain/",
            "http://router.home.arpa/",
            "http://ip6-localhost/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://metadata.goog/computeMetadata/v1/",
            "http://metadata.azure.internal/",
        ],
    )
    def test_blocked_hostnames_and_suffixes(self, url: str) -> None:
        with pytest.raises(UnsafeUrlError):
            validate_url(url, resolve_dns=False)


class TestBlockedPrivateAndMetadataIPs:
    @pytest.mark.parametrize(
        "url",
        [
            # Loopback
            "http://127.0.0.1/",
            "http://127.0.0.2:8080/",
            "http://[::1]/",
            # Private IPv4 (RFC 1918) & CGNAT (RFC 6598)
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://172.31.255.254/",
            "http://192.168.1.1/",
            "http://100.64.0.1/",
            # Unspecified & multicast
            "http://0.0.0.0/",
            "http://[::]/",
            "http://224.0.0.1/",
            "http://[ff02::1]/",
            # Link-local & cloud metadata
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/latest/meta-data/",
            "http://[fe80::1]/",
            "http://[fd00:ec2::254]/latest/meta-data/",
            # Private IPv6 (ULA)
            "http://[fc00::1]/",
            "http://[fd12:3456:789a::1]/",
            # IPv4-mapped IPv6
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:10.0.0.1]/",
            "http://[::ffff:169.254.169.254]/latest/meta-data/",
        ],
    )
    def test_blocked_ip_literals(self, url: str) -> None:
        with pytest.raises(UnsafeUrlError):
            validate_url(url, resolve_dns=False)


class TestObfuscatedIPsAndDnsResolution:
    @pytest.mark.parametrize(
        ("url", "resolved_ip"),
        [
            ("http://2130706433/", "127.0.0.1"),
            ("http://0x7f000001/", "127.0.0.1"),
            ("http://0177.0.0.1/", "127.0.0.1"),
            ("http://127.1/", "127.0.0.1"),
            ("http://2852039166/latest/meta-data/", "169.254.169.254"),
        ],
    )
    def test_obfuscated_ips_blocked_via_dns_resolution(
        self, url: str, resolved_ip: str
    ) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                return_value=_fake_addrinfo(resolved_ip),
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_url(url)

    @pytest.mark.parametrize(
        "resolved_ip",
        [
            "127.0.0.1",
            "10.20.30.40",
            "172.20.0.5",
            "192.168.0.10",
            "169.254.169.254",
            "::1",
            "fe80::1",
            "fd00::1",
            "::ffff:127.0.0.1",
        ],
    )
    def test_dns_resolving_to_private_range_is_blocked(self, resolved_ip: str) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                return_value=_fake_addrinfo(resolved_ip),
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_url("https://rebind.attacker.example/secret")

    def test_mixed_public_and_private_dns_records_blocked(self) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                return_value=_fake_addrinfo("93.184.216.34", "10.0.0.5"),
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_url("https://dual-record.example.com/")

    def test_dns_resolution_failure_raises_unsafe_url_error(self) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                side_effect=socket.gaierror("Name or service not known"),
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_url("https://nonexistent.invalid.example/")

    def test_non_string_sockaddr_raises_unsafe_url_error(self) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                return_value=[(socket.AF_UNSPEC, socket.SOCK_STREAM, 0, "", (0, b""))],
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_url("https://non-ip.example/")


class TestRedirectValidation:
    def test_safe_relative_and_public_redirects(self) -> None:
        with patch(
            "app.security.url_safety.socket.getaddrinfo",
            return_value=_fake_addrinfo("93.184.216.34"),
        ):
            assert (
                validate_redirect("https://example.com/start", "/next?ok=1")
                == "https://example.com/next?ok=1"
            )
            assert (
                validate_redirect("https://example.com/start", "https://cdn.example.org/doc")
                == "https://cdn.example.org/doc"
            )

    @pytest.mark.parametrize(
        "location",
        [
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://localhost:8080/internal",
            "file:///etc/passwd",
            "//10.0.0.1/secret",
            "",
        ],
    )
    def test_unsafe_redirect_targets_blocked(self, location: str) -> None:
        with pytest.raises(UnsafeUrlError):
            validate_redirect("https://example.com/start", location, resolve_dns=False)

    def test_redirect_to_private_dns_target_blocked(self) -> None:
        with (
            patch(
                "app.security.url_safety.socket.getaddrinfo",
                return_value=_fake_addrinfo("192.168.1.50"),
            ),
            pytest.raises(UnsafeUrlError),
        ):
            validate_redirect("https://example.com/start", "https://internal-alias.example/")


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
    ],
)
def test_private_addresses_are_not_public(ip: str) -> None:
    assert not is_public_ip(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_addresses_are_public(ip: str) -> None:
    assert is_public_ip(ip)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file",
        "javascript:alert(1)",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://localhost/",
        "http://2130706433/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/admin",
        "http://user:pass@8.8.8.8/",
        "http://8.8.8.8:8080/",
        "http://",
        "",
        "http://8.8.8.8/" + "a" * 3000,
    ],
)
def test_unsafe_urls_are_blocked(url: str) -> None:
    with pytest.raises(UnsafeUrl):
        asyncio.run(check_url(url))


def test_public_ip_url_is_allowed() -> None:
    assert asyncio.run(check_url("https://8.8.8.8/")) == "https://8.8.8.8/"


def test_remaining_url_safety_edge_branches() -> None:
    # Lines 69, 71-73: 6to4 (wrapping 127.0.0.1) and Teredo (wrapping private/non-global) IPv6.
    assert not is_public_ip("2002:7f00:0001::1")
    assert not is_public_ip("2001:0000:4136:e378:8000:63bf:3fff:fdd2")

    # Line 96: hostname consisting solely of dots normalizes to empty.
    with pytest.raises(UnsafeUrl, match="empty"):
        validate_url("http://./", resolve_dns=False)

    # Line 127: empty DNS record list.
    with (
        patch("app.security.url_safety.socket.getaddrinfo", return_value=[]),
        pytest.raises(UnsafeUrl, match="No DNS records"),
    ):
        validate_url("https://empty-dns.example/")

    # Lines 138-139: invalid IP string returned by DNS resolver.
    with (
        patch(
            "app.security.url_safety.socket.getaddrinfo",
            return_value=_fake_addrinfo("not-an-ip"),
        ),
        pytest.raises(UnsafeUrl, match="Invalid resolved IP"),
    ):
        validate_url("https://bad-ip.example/")

    # Line 161: non-string URL passed to validate_url_and_resolve.
    with pytest.raises(UnsafeUrl, match="must be a string"):
        validate_url(123)  # type: ignore[arg-type]

    # Line 193: netloc present (port only) but hostname is None.
    with pytest.raises(UnsafeUrl, match="valid hostname"):
        validate_url("https://:443/", resolve_dns=False)

    # Line 208: public literal IP with resolve_dns=False returns [str(literal_ip)].
    assert validate_url_and_resolve("https://8.8.8.8/", resolve_dns=False) == (
        "https://8.8.8.8/",
        ["8.8.8.8"],
    )

    # Line 241: non-string URL passed to check_url.
    with pytest.raises(UnsafeUrl, match="must be a string"):
        asyncio.run(check_url(123))  # type: ignore[arg-type]
