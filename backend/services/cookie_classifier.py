"""Deterministic cookie classifier matching `CookieClassifier.java` verbatim.

Categories (evaluated in exact original order):
1. Essential
2. Analytics
3. Advertising
4. Functional
5. Unknown (fallback)

Limitations (preserved intentionally for parity — do NOT silently alter rules):
- Name-only matching misses unknown, renamed, vendor-specific, and obfuscated cookies
  (e.g. `__Secure-STRP`, `__cf_bm`, `fr`, `amplitude_id_*` all classify as `Unknown`).
- Common names like `sessionid`, `language`, or `theme` can be misclassified if a site
  reuses them for tracking or non-standard purposes.
- No behavioral, cookie-value, payload, or vendor-database inspection is performed
  (cookie values are intentionally excluded for privacy).
- Case normalization uses lowercase (`str.lower()`), matching ASCII `Locale.ROOT` behavior.
"""

from __future__ import annotations

from typing import Literal

CookieCategory = Literal["Essential", "Analytics", "Advertising", "Functional", "Unknown"]

COOKIE_CATEGORIES: tuple[CookieCategory, ...] = (
    "Essential",
    "Analytics",
    "Advertising",
    "Functional",
    "Unknown",
)

ESSENTIAL_COOKIES: frozenset[str] = frozenset(
    {
        "aec",
        "jsessionid",
        "phpsessid",
        "sessionid",
        "csrftoken",
    }
)

ANALYTICS_COOKIES: frozenset[str] = frozenset(
    {
        "_ga",
        "_gid",
        "_gat",
    }
)

ANALYTICS_PREFIXES: tuple[str, ...] = ("_ga_",)

ADVERTISING_COOKIES: frozenset[str] = frozenset(
    {
        "nid",
        "_fbp",
        "_gcl_au",
        "ide",
    }
)

FUNCTIONAL_COOKIES: frozenset[str] = frozenset(
    {
        "language",
        "theme",
        "preferences",
    }
)


def classify_cookie(name: str | None) -> CookieCategory:
    """Classify a cookie name using the exact deterministic rules from Java."""
    if name is None:
        return "Unknown"

    normalized = name.lower()

    if normalized in ESSENTIAL_COOKIES:
        return "Essential"

    if normalized in ANALYTICS_COOKIES or normalized.startswith(ANALYTICS_PREFIXES):
        return "Analytics"

    if normalized in ADVERTISING_COOKIES:
        return "Advertising"

    if normalized in FUNCTIONAL_COOKIES:
        return "Functional"

    return "Unknown"


class CookieClassifier:
    """Service wrapper preserving `CookieClassifier.classify(String name)`."""

    def classify(self, name: str | None) -> CookieCategory:
        """Return deterministic cookie category for `name`."""
        return classify_cookie(name)
