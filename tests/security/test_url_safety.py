import pytest

from app.security.url_safety import UnsafeUrl, check_url, is_public_ip


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
     "0.0.0.0", "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1"],
)
def test_private_addresses_are_not_public(ip):
    assert not is_public_ip(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_addresses_are_public(ip):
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
async def test_unsafe_urls_are_blocked(url):
    with pytest.raises(UnsafeUrl):
        await check_url(url)


async def test_public_ip_url_is_allowed():
    assert await check_url("https://8.8.8.8/") == "https://8.8.8.8/"
