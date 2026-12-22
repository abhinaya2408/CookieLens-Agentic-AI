"""Deterministic cookie party identification matching `CookiePartyService.java` verbatim.

Original logic:
1. Extract hostname from final navigated URL and lowercase it.
2. Lowercase cookie `domain`.
3. If `cookie_domain` starts with `.`, remove ONLY the single leading `.`.
4. If `host == cookie_domain` or `host.endswith("." + cookie_domain)` -> `"First-party"`.
5. Otherwise -> `"Third-party"`.

Limitations (preserved intentionally for parity — do NOT silently alter rules):
- Does not use the Public Suffix List (eTLD+1): sibling subdomains such as
  `app.example.com` vs `www.example.com` classify as `"Third-party"` even when
  operated by the same site.
- Overly broad suffix domains (e.g. `.com` or `.co.uk`, if ever present) would
  satisfy `host.endswith("." + cookie_domain)` and return `"First-party"`.
- Cannot detect CNAME cloaking where a first-party subdomain aliases a third-party tracker.
- Does not consider scheme or port differences (`SameSite` / same-origin vs same-site).
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

CookieParty = Literal["First-party", "Third-party"]

FIRST_PARTY: CookieParty = "First-party"
THIRD_PARTY: CookieParty = "Third-party"


def identify_cookie_party(url: str, domain: str | None) -> CookieParty:
    """Return `"First-party"` or `"Third-party"` matching `CookiePartyService.java`."""
    if not url or not isinstance(url, str):
        raise ValueError("Invalid website URL")

    try:
        host = urlsplit(url).hostname
    except ValueError as exc:
        raise ValueError("Invalid website URL") from exc
    if not host:
        raise ValueError("Invalid website URL")

    normalized_host = host.lower()
    if domain is None or not domain:
        return THIRD_PARTY

    cookie_domain = domain.lower()
    if cookie_domain.startswith("."):
        cookie_domain = cookie_domain[1:]

    if not cookie_domain:
        return THIRD_PARTY

    if normalized_host == cookie_domain or normalized_host.endswith("." + cookie_domain):
        return FIRST_PARTY

    return THIRD_PARTY


class CookiePartyService:
    """Service wrapper preserving `CookiePartyService.identify(String url, String domain)`."""

    def identify(self, url: str, domain: str | None) -> CookieParty:
        """Return `"First-party"` or `"Third-party"` for `(url, domain)`."""
        return identify_cookie_party(url, domain)
