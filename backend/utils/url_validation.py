"""URL validation and SSRF defense equivalent to `UrlValidationService.java`.

Enforces:
- HTTP and HTTPS schemes only (rejects `file:`, `ftp:`, `javascript:`, `data:`, etc.).
- No embedded userinfo/credentials or authority confusion (`@`, backslashes, control chars).
- Rejection of localhost, cloud metadata hostnames, and non-public suffixes.
- Safe IPv4 and IPv6 checks including IPv4-mapped IPv6, 6to4, Teredo, obfuscated
  integer/hex/octal IPv4 literals, loopback, private, link-local, multicast,
  unspecified, reserved, CGNAT, documentation, and benchmarking ranges.
- DNS resolution checks rejecting destinations where ANY resolved IP is non-public.
- Redirect and outbound browser request URL validation.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from urllib.parse import urljoin, urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
DnsResolver = Callable[[str, int], Sequence[str]]

ERR_INVALID_URL = "Invalid website URL"
ERR_UNSUPPORTED_PROTOCOL = "Only HTTP and HTTPS are allowed"
ERR_PRIVATE_NETWORK = "Private network URLs are not allowed"
ERR_UNREACHABLE = "Invalid or unreachable website"

MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "ip6-localhost",
        "ip6-loopback",
    }
)

BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

# Extra non-public CIDR ranges for defense-in-depth across Python versions.
_EXTRA_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),     # CGNAT (RFC 6598)
    ipaddress.ip_network("169.254.0.0/16"),    # Link-local / cloud metadata
    ipaddress.ip_network("192.0.0.0/24"),      # IETF protocol assignments
    ipaddress.ip_network("192.0.2.0/24"),      # TEST-NET-1
    ipaddress.ip_network("198.18.0.0/15"),     # Benchmarking
    ipaddress.ip_network("198.51.100.0/24"),   # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),    # TEST-NET-3
    ipaddress.ip_network("240.0.0.0/4"),       # Reserved
    ipaddress.ip_network("2001:db8::/32"),     # IPv6 documentation
    ipaddress.ip_network("fc00::/7"),          # IPv6 unique local
    ipaddress.ip_network("fe80::/10"),         # IPv6 link-local
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class UrlValidationError(ValueError):
    """Raised when a URL fails safety or syntax validation.

    Subclasses `ValueError` (analogous to Java `IllegalArgumentException`) so
    API handlers can safely return HTTP 400 without leaking internal details.
    """


def _default_dns_resolver(host: str, port: int) -> list[str]:
    """Resolve `host` to all IPv4 and IPv6 address strings using system DNS."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if ip_str not in seen:
            seen.add(ip_str)
            addresses.append(ip_str)
    return addresses


def _is_blocked_ip(addr: IPAddress) -> bool:
    """Return True if an IPv4 or IPv6 address is non-public or unsafe to access."""
    if isinstance(addr, ipaddress.IPv6Address):
        # Explicitly inspect embedded IPv4 addresses (::ffff:127.0.0.1, 6to4, Teredo).
        if addr.ipv4_mapped is not None:
            return _is_blocked_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None and _is_blocked_ip(addr.sixtofour):
            return True
        if addr.teredo is not None:
            server_ip, client_ip = addr.teredo
            if _is_blocked_ip(server_ip) or _is_blocked_ip(client_ip):
                return True
        if addr.is_site_local:
            return True

    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_reserved
        or not addr.is_global
    ):
        return True

    for network in _EXTRA_BLOCKED_NETWORKS:
        if addr.version == network.version and addr in network:
            return True

    return False


def _parse_ip_literal(host: str) -> IPAddress | None:
    """Parse standard and obfuscated IPv4/IPv6 literals; return None for hostnames."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    # Detect obfuscated IPv4 notations such as 2130706433, 0x7f000001, 0177.0.0.1, 127.1.
    try:
        packed = socket.inet_aton(host)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def _is_blocked_hostname(host: str) -> bool:
    """Return True for localhost, cloud metadata names, and internal-only suffixes."""
    normalized = host.rstrip(".").lower()
    if not normalized:
        return True
    if normalized in BLOCKED_HOSTNAMES:
        return True
    return any(normalized.endswith(suffix) for suffix in BLOCKED_HOST_SUFFIXES)


def extract_origin(url: str) -> str:
    """Return `scheme://host[:port]` without path, query parameters, or fragments."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise UrlValidationError(ERR_INVALID_URL) from exc

    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname
    if not scheme or not host:
        raise UrlValidationError(ERR_INVALID_URL)
    formatted_host = f"[{host}]" if ":" in host else host
    if port is not None:
        return f"{scheme}://{formatted_host}:{port}"
    return f"{scheme}://{formatted_host}"


class UrlValidator:
    """Validates external website URLs, redirects, and outbound browser requests."""

    def __init__(
        self,
        resolver: DnsResolver | None = None,
        *,
        max_url_length: int = MAX_URL_LENGTH,
    ) -> None:
        self._resolver = resolver or _default_dns_resolver
        self._max_url_length = max_url_length

    def validate(self, url: str) -> str:
        """Validate a URL for safe public HTTP/HTTPS access.

        Raises `UrlValidationError` with safe, original-parity error messages.
        """
        if not isinstance(url, str):
            raise UrlValidationError(ERR_INVALID_URL)

        candidate = url.strip()
        if (
            not candidate
            or len(candidate) > self._max_url_length
            or _CONTROL_CHAR_RE.search(candidate)
        ):
            raise UrlValidationError(ERR_INVALID_URL)

        try:
            parsed = urlsplit(candidate)
        except ValueError as exc:
            raise UrlValidationError(ERR_INVALID_URL) from exc

        scheme = (parsed.scheme or "").lower()
        if not scheme:
            raise UrlValidationError(ERR_INVALID_URL)
        if scheme not in ALLOWED_SCHEMES:
            raise UrlValidationError(ERR_UNSUPPORTED_PROTOCOL)

        if "\\" in parsed.netloc:
            raise UrlValidationError(ERR_INVALID_URL)

        # Reject any embedded userinfo / credentials (`user:pass@host` or `host@other`).
        if (
            parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
        ):
            raise UrlValidationError(ERR_INVALID_URL)

        try:
            port = parsed.port
        except ValueError as exc:
            raise UrlValidationError(ERR_INVALID_URL) from exc

        hostname = parsed.hostname
        if not hostname:
            raise UrlValidationError(ERR_INVALID_URL)

        # Reject IPv6 zone identifiers (e.g., fe80::1%eth0).
        if "%" in hostname:
            raise UrlValidationError(ERR_PRIVATE_NETWORK)

        if _is_blocked_hostname(hostname):
            raise UrlValidationError(ERR_PRIVATE_NETWORK)

        literal_ip = _parse_ip_literal(hostname)
        if literal_ip is not None:
            if _is_blocked_ip(literal_ip):
                raise UrlValidationError(ERR_PRIVATE_NETWORK)
            return candidate

        resolved_port = port if port is not None else (443 if scheme == "https" else 80)
        try:
            resolved_ips = list(self._resolver(hostname, resolved_port))
        except UrlValidationError:
            raise
        except Exception as exc:
            raise UrlValidationError(ERR_UNREACHABLE) from exc

        if not resolved_ips:
            raise UrlValidationError(ERR_UNREACHABLE)

        for ip_str in resolved_ips:
            # Strip IPv6 zone IDs if returned by OS resolver.
            clean_ip = ip_str.split("%", 1)[0]
            try:
                addr = ipaddress.ip_address(clean_ip)
            except ValueError as exc:
                raise UrlValidationError(ERR_UNREACHABLE) from exc

            if _is_blocked_ip(addr):
                raise UrlValidationError(ERR_PRIVATE_NETWORK)

        return candidate

    def validate_redirect(self, target_url: str, *, base_url: str | None = None) -> str:
        """Resolve (if relative) and validate an HTTP redirect `Location` target."""
        if not isinstance(target_url, str) or not target_url.strip():
            raise UrlValidationError(ERR_INVALID_URL)
        resolved = urljoin(base_url, target_url.strip()) if base_url else target_url.strip()
        return self.validate(resolved)

    def validate_request_url(self, request_url: str) -> str:
        """Validate an outbound browser request URL (main frame, iframe, XHR, asset)."""
        return self.validate(request_url)


_default_validator = UrlValidator()


def validate_url(url: str) -> str:
    """Validate a public HTTP/HTTPS URL using the default `UrlValidator`."""
    return _default_validator.validate(url)


def validate_redirect_url(target_url: str, *, base_url: str | None = None) -> str:
    """Validate an HTTP redirect target using the default `UrlValidator`."""
    return _default_validator.validate_redirect(target_url, base_url=base_url)


def validate_request_url(request_url: str) -> str:
    """Validate an outbound browser request URL using the default `UrlValidator`."""
    return _default_validator.validate_request_url(request_url)
