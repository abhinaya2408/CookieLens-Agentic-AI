"""Parity tests for deterministic cookie classification and party identification.

Fixtures are derived directly from `CookieClassifier.java`, `CookiePartyService.java`,
and the original CookieLens README sample cookies (`AEC`, `NID`, `__Secure-STRP`).
"""

from __future__ import annotations

import pytest

from backend.services.cookie_classifier import (
    COOKIE_CATEGORIES,
    CookieClassifier,
    classify_cookie,
)
from backend.services.cookie_party import (
    FIRST_PARTY,
    THIRD_PARTY,
    CookiePartyService,
    identify_cookie_party,
)
from backend.tools.cookie_analysis_tools import (
    build_cookie_classification_tool,
    build_cookie_party_tool,
    run_cookie_classification_tool,
    run_cookie_party_tool,
)

# Exact parity matrix mirroring CookieClassifier.java rule-by-rule.
CLASSIFICATION_FIXTURES: list[tuple[str, str]] = [
    # Original README examples
    ("AEC", "Essential"),
    ("NID", "Advertising"),
    ("__Secure-STRP", "Unknown"),
    # Essential (exact matches)
    ("aec", "Essential"),
    ("JSESSIONID", "Essential"),
    ("phpsessid", "Essential"),
    ("SessionId", "Essential"),
    ("CSRFTOKEN", "Essential"),
    # Analytics (exact + _ga_ prefix)
    ("_ga", "Analytics"),
    ("_GA", "Analytics"),
    ("_gid", "Analytics"),
    ("_gat", "Analytics"),
    ("_ga_ABC123XYZ", "Analytics"),
    ("_GA_999999", "Analytics"),
    ("_ga_", "Analytics"),
    # Advertising (exact matches)
    ("nid", "Advertising"),
    ("_fbp", "Advertising"),
    ("_FBP", "Advertising"),
    ("_gcl_au", "Advertising"),
    ("IDE", "Advertising"),
    ("ide", "Advertising"),
    # Functional (exact matches)
    ("language", "Functional"),
    ("THEME", "Functional"),
    ("Preferences", "Functional"),
    # Unknown (fallback — must NOT match substrings/unlisted cookies)
    ("", "Unknown"),
    ("aec_extra", "Unknown"),
    ("my_sessionid", "Unknown"),
    ("_ga123", "Unknown"),
    ("_gid_extra", "Unknown"),
    ("nid_test", "Unknown"),
    ("language_pref", "Unknown"),
    ("__cf_bm", "Unknown"),
    ("fr", "Unknown"),
    ("custom_tracker", "Unknown"),
]

# Exact parity matrix mirroring CookiePartyService.java.
PARTY_FIXTURES: list[tuple[str, str, str]] = [
    # Exact hostname match
    ("https://example.com", "example.com", FIRST_PARTY),
    ("https://EXAMPLE.COM/path?a=1", "example.com", FIRST_PARTY),
    # Leading single dot stripped
    ("https://www.google.com/", ".google.com", FIRST_PARTY),
    ("https://google.com", ".GOOGLE.COM", FIRST_PARTY),
    ("https://sub.www.google.com/search", ".google.com", FIRST_PARTY),
    # Subdomain matches parent cookie domain without dot
    ("https://news.example.com", "example.com", FIRST_PARTY),
    # Third-party mismatches
    ("https://www.example.com", ".doubleclick.net", THIRD_PARTY),
    ("https://www.example.com", "ads.tracker.com", THIRD_PARTY),
    # Partial suffix non-match (not separated by a dot!)
    ("https://notexample.com", "example.com", THIRD_PARTY),
    ("https://evilgoogle.com", ".google.com", THIRD_PARTY),
    # Original rule quirk preserved: sibling subdomains are Third-party (no eTLD+1/PSL)
    ("https://app.example.com", "www.example.com", THIRD_PARTY),
    ("https://app.example.com", ".www.example.com", THIRD_PARTY),
    # Original rule quirk preserved: only ONE leading dot is stripped
    ("https://example.com", "..example.com", THIRD_PARTY),
    # Port ignored in hostname comparison
    ("http://example.com:8080/page", "example.com", FIRST_PARTY),
]


def test_supported_categories_exact_list() -> None:
    assert COOKIE_CATEGORIES == (
        "Essential",
        "Analytics",
        "Advertising",
        "Functional",
        "Unknown",
    )


@pytest.mark.parametrize("name,expected", CLASSIFICATION_FIXTURES)
def test_classify_cookie_exact_java_parity(name: str, expected: str) -> None:
    classifier = CookieClassifier()
    assert classify_cookie(name) == expected
    assert classifier.classify(name) == expected


def test_classify_cookie_handles_none_safely() -> None:
    # Documented safety improvement vs Java NullPointerException on null input.
    assert classify_cookie(None) == "Unknown"


@pytest.mark.parametrize("url,domain,expected", PARTY_FIXTURES)
def test_identify_cookie_party_exact_java_parity(
    url: str,
    domain: str,
    expected: str,
) -> None:
    service = CookiePartyService()
    assert identify_cookie_party(url, domain) == expected
    assert service.identify(url, domain) == expected


def test_identify_cookie_party_handles_none_empty_and_invalid_url() -> None:
    assert identify_cookie_party("https://example.com", None) == THIRD_PARTY
    assert identify_cookie_party("https://example.com", "") == THIRD_PARTY
    assert identify_cookie_party("https://example.com", ".") == THIRD_PARTY

    with pytest.raises(ValueError, match="Invalid website URL"):
        identify_cookie_party("", "example.com")

    with pytest.raises(ValueError, match="Invalid website URL"):
        identify_cookie_party("not-a-valid-url", "example.com")

    with pytest.raises(ValueError, match="Invalid website URL"):
        identify_cookie_party("http://[invalid", "example.com")


def test_reusable_langgraph_classification_and_party_tools() -> None:
    cls_out = run_cookie_classification_tool("_ga_XYZ123")
    assert cls_out.to_payload() == {"name": "_ga_XYZ123", "category": "Analytics"}

    party_out = run_cookie_party_tool("https://www.google.com/privacy", ".google.com")
    assert party_out.to_payload() == {
        "url": "https://www.google.com/privacy",
        "domain": ".google.com",
        "party": "First-party",
    }

    cls_tool = build_cookie_classification_tool()
    assert cls_tool.name == "classify_cookie"
    assert cls_tool.invoke({"name": "NID"}) == {"name": "NID", "category": "Advertising"}

    party_tool = build_cookie_party_tool()
    assert party_tool.name == "identify_cookie_party"
    assert party_tool.invoke(
        {"url": "https://www.google.com", "domain": ".doubleclick.net"}
    ) == {
        "url": "https://www.google.com",
        "domain": ".doubleclick.net",
        "party": "Third-party",
    }
