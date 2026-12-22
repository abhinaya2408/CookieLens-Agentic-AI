"""Unit tests for URL validation, IPv4/IPv6 checks, DNS checks, and redirect validation.

No real private network targets or live external DNS calls are made.
"""

from __future__ import annotations

import socket

import pytest

from backend.utils.url_validation import (
    ERR_INVALID_URL,
    ERR_PRIVATE_NETWORK,
    ERR_UNREACHABLE,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
    extract_origin,
)


def _public_resolver(host: str, _port: int) -> list[str]:
    mapping = {
        "example.com": ["93.184.216.34"],
        "www.google.com": ["142.250.190.4"],
        "ipv6.example.com": ["2606:2800:220:1:248:1893:25c8:1946"],
        "dual.example.com": ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"],
        "mixed.example.com": ["93.184.216.34", "10.0.0.5"],
        "private.example.com": ["192.168.1.10"],
        "loopback.example.com": ["127.0.0.1"],
        "mapped.example.com": ["::ffff:169.254.169.254"],
        "ipv6-local.example.com": ["fe80::1"],
        "ipv6-ula.example.com": ["fd00::1"],
        "empty.example.com": [],
    }
    if host not in mapping:
        raise socket.gaierror("DNS lookup failed")
    return mapping[host]


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_public_resolver)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://example.com/",
        "https://www.google.com/privacy?hl=en#cookies",
        "https://example.com:8443/path",
        "https://ipv6.example.com",
        "https://dual.example.com/cookies",
        "http://93.184.216.34",
        "https://[2606:2800:220:1:248:1893:25c8:1946]:8443/test",
    ],
)
def test_valid_public_urls_allowed(validator: UrlValidator, url: str) -> None:
    assert validator.validate(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com",
        "https://",
        "https:///path",
        "https://example.com:notaport",
        "https://example.com:99999",
        "https://example.com/\r\nInjected: header",
        "https://example.com\x00.evil",
        "https://example.com\\@127.0.0.1",
        "https://" + "a" * 2050 + ".example.com",
        "http://user:pass@example.com",
        "https://admin@example.com",
        "http://example.com@127.0.0.1",
    ],
)
def test_invalid_urls_and_embedded_credentials_rejected(
    validator: UrlValidator,
    url: str,
) -> None:
    with pytest.raises(UrlValidationError, match=ERR_INVALID_URL):
        validator.validate(url)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "file:///C:/Windows/System32/drivers/etc/hosts",
        "ftp://example.com/resource",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "gopher://127.0.0.1:6379/_INFO",
        "chrome://settings",
        "chrome-extension://abcdefghijklmnopabcdefghijklmnop/popup.html",
        "ws://example.com/socket",
        "wss://example.com/socket",
        "view-source:https://example.com",
    ],
)
def test_unsupported_protocols_rejected(validator: UrlValidator, url: str) -> None:
    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        validator.validate(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost",
        "http://localhost:8080/api/hello",
        "http://LOCALHOST./",
        "http://app.localhost",
        "http://printer.local",
        "http://service.internal",
        "http://router.home.arpa",
        "http://metadata",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://metadata.goog",
        "http://127.0.0.1",
        "http://127.255.255.254",
        "http://0.0.0.0",
        "http://10.0.0.1",
        "http://172.16.0.1",
        "http://172.31.255.254",
        "http://192.168.1.1",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1",
        "http://224.0.0.1",
        "http://240.0.0.1",
        "http://192.0.2.1",
        "http://198.18.0.1",
        "http://198.51.100.1",
        "http://203.0.113.1",
        "http://255.255.255.255",
        # Obfuscated IPv4 notations
        "http://2130706433",
        "http://0x7f000001",
        "http://0177.0.0.1",
        "http://127.1",
        # IPv6 non-public / mapped / zone IDs
        "http://[::1]",
        "http://[::]",
        "http://[fc00::1]",
        "http://[fd12:3456::1]",
        "http://[fe80::1]",
        "http://[fe80::1%25eth0]",
        "http://[ff02::1]",
        "http://[::ffff:127.0.0.1]",
        "http://[::ffff:10.0.0.1]",
        "http://[::ffff:169.254.169.254]",
        "http://[2001:db8::1]",
        "http://[2002:7f00:0001::1]",
    ],
)
def test_private_loopback_and_non_public_destinations_rejected(
    validator: UrlValidator,
    url: str,
) -> None:
    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        validator.validate(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://mixed.example.com",
        "https://private.example.com",
        "https://loopback.example.com",
        "https://mapped.example.com",
        "https://ipv6-local.example.com",
        "https://ipv6-ula.example.com",
    ],
)
def test_dns_resolving_to_any_non_public_ip_rejected(
    validator: UrlValidator,
    url: str,
) -> None:
    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        validator.validate(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://missing.example.com",
        "https://empty.example.com",
    ],
)
def test_dns_failure_or_empty_resolution_returns_unreachable(
    validator: UrlValidator,
    url: str,
) -> None:
    with pytest.raises(UrlValidationError, match=ERR_UNREACHABLE):
        validator.validate(url)


def test_redirect_validation_relative_and_blocked(validator: UrlValidator) -> None:
    assert (
        validator.validate_redirect("/privacy", base_url="https://example.com/home")
        == "https://example.com/privacy"
    )
    assert (
        validator.validate_redirect("https://www.google.com/policies")
        == "https://www.google.com/policies"
    )

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        validator.validate_redirect(
            "http://169.254.169.254/latest/meta-data/",
            base_url="https://example.com",
        )
    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        validator.validate_redirect("file:///etc/passwd", base_url="https://example.com")


def test_extract_origin_strips_path_and_query_and_brackets_ipv6() -> None:
    assert extract_origin("https://www.google.com/search?q=secret#top") == "https://www.google.com"
    assert extract_origin("http://example.com:8080/path") == "http://example.com:8080"
    assert (
        extract_origin("https://[2606:2800:220:1:248:1893:25c8:1946]:8443/a")
        == "https://[2606:2800:220:1:248:1893:25c8:1946]:8443"
    )
    with pytest.raises(UrlValidationError, match=ERR_INVALID_URL):
        extract_origin("https://example.com:badport/a")
