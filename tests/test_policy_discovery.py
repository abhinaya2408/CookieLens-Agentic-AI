"""Automated tests for automatic privacy policy discovery and `/api/policy/discover`.

All Playwright interactions and DNS resolutions are mocked offline.
No live browser launch or private network scan occurs.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.services.policy_discovery import (
    DEFAULT_DISCOVERY_WAIT_MS,
    ERR_POLICY_NOT_FOUND,
    ERR_UNABLE_TO_DISCOVER,
    PolicyDiscoveryError,
    PolicyDiscoveryService,
    resolve_candidate_url,
    score_policy_link,
    select_best_policy_link,
)
from backend.tools.policy_tools import (
    build_policy_discovery_tool,
    run_policy_discovery_tool,
)
from backend.utils.url_validation import (
    ERR_PRIVATE_NETWORK,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
)


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com", "cdn.example.com", "legal.example.com"}:
        return ["93.184.216.34"]
    if host == "internal.example.com":
        return ["10.0.0.5"]
    raise OSError("DNS lookup failed")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(
    *,
    links: list[dict[str, Any]] | None = None,
    final_url: str = "https://www.example.com/",
    goto_side_effect: Exception | None = None,
    evaluate_side_effect: Exception | None = None,
):
    locator = MagicMock()
    locator.evaluate_all = AsyncMock(
        return_value=links if links is not None else [],
        side_effect=evaluate_side_effect,
    )

    page = MagicMock()
    page.url = final_url
    page.goto = AsyncMock(side_effect=goto_side_effect)
    page.wait_for_timeout = AsyncMock()
    page.on = MagicMock()
    page.locator = MagicMock(return_value=locator)
    page.close = AsyncMock()

    context = MagicMock()
    context.route = AsyncMock()
    context.new_page = AsyncMock(return_value=page)
    context.set_default_timeout = MagicMock()
    context.set_default_navigation_timeout = MagicMock()
    context.close = AsyncMock()

    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()

    chromium = MagicMock()
    chromium.launch = AsyncMock(return_value=browser)

    playwright = MagicMock()
    playwright.chromium = chromium
    playwright.stop = AsyncMock()

    starter = AsyncMock(return_value=playwright)
    return starter, playwright, browser, context, page


@pytest.mark.parametrize(
    "text,href,expected",
    [
        ("Privacy Policy", "https://example.com/privacy", 15),
        ("Read our Privacy Statement", "https://example.com/legal/privacy-statement", 15),
        ("Privacy Notice", "https://example.com/notice", 10),
        ("Privacy Notice", "https://example.com/privacy-notice", 15),
        ("  Privacy  ", "https://example.com/privacy", 13),
        ("Privacy", "https://example.com/legal", 8),
        ("Legal Info", "https://example.com/privacy", 5),
        # Cumulative rule match: "privacy policy" + "privacy notice" + href "privacy"
        ("Privacy Policy & Privacy Notice", "https://example.com/privacy", 25),
        ("Terms of Service", "https://example.com/terms", 0),
        ("", "", 0),
        (None, None, 0),
    ],
)
def test_score_policy_link_exact_java_parity(
    text: str | None,
    href: str | None,
    expected: int,
) -> None:
    assert score_policy_link(text, href) == expected


def test_resolve_candidate_url_handles_relative_and_empty() -> None:
    base = "https://www.example.com/en/home"
    assert resolve_candidate_url("/privacy", base_url=base) == "https://www.example.com/privacy"
    assert resolve_candidate_url("legal/privacy.html", base_url=base) == "https://www.example.com/en/legal/privacy.html"
    assert resolve_candidate_url("//cdn.example.com/privacy", base_url=base) == "https://cdn.example.com/privacy"
    assert resolve_candidate_url("   ", base_url=base) is None
    assert resolve_candidate_url(None, base_url=base) is None


def test_select_best_policy_link_multiple_candidates_ties_and_invalid_skip(
    validator: UrlValidator,
) -> None:
    links = [
        {"text": "About", "href": "/about"},
        {"text": "Privacy", "href": "/privacy"},                          # 13 (valid)
        {"text": "Privacy Policy", "href": "http://127.0.0.1/privacy"},   # 15 (BLOCKED -> skipped)
        {"text": "Privacy Policy", "href": "file:///etc/privacy"},        # 15 (BLOCKED -> skipped)
        {"text": "Privacy Policy", "href": "https://internal.example.com/privacy"},  # 15 (BLOCKED -> skipped)
        {"text": "Privacy Policy", "href": "/legal/privacy-policy"},      # 15 (FIRST valid winner)
        {"text": "Privacy Statement", "href": "/other-privacy"},          # 15 (tie -> ignored)
    ]

    best_url, best_score = select_best_policy_link(
        links,
        base_url="https://www.example.com/home",
        validator=validator,
    )
    assert best_url == "https://www.example.com/legal/privacy-policy"
    assert best_score == 15


def test_service_discovers_relative_link_and_cleans_up_browser(
    validator: UrlValidator,
) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        links=[
            {"text": "Terms", "href": "/terms"},
            {"text": "Privacy Policy", "href": "/privacy"},
        ],
        final_url="https://www.example.com/welcome",
    )
    service = PolicyDiscoveryService(validator=validator, playwright_starter=starter)

    result = asyncio.run(service.discover_policy_details("https://example.com"))
    assert result.to_api_dict() == {"policyUrl": "https://www.example.com/privacy"}
    assert result.score == 15
    assert result.candidates_evaluated == 2

    context_kwargs = browser.new_context.call_args.kwargs
    assert context_kwargs["service_workers"] == "block"
    assert context_kwargs["accept_downloads"] is False
    context.route.assert_awaited_once()
    page.wait_for_timeout.assert_awaited_once_with(DEFAULT_DISCOVERY_WAIT_MS)
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_service_raises_when_policy_missing_or_only_invalid_candidates(
    validator: UrlValidator,
) -> None:
    starter, *_ = _make_fake_playwright(
        links=[
            {"text": "Contact", "href": "/contact"},
            {"text": "Privacy Policy", "href": "http://169.254.169.254/privacy"},
        ],
    )
    service = PolicyDiscoveryService(validator=validator, playwright_starter=starter)

    with pytest.raises(PolicyDiscoveryError, match=ERR_POLICY_NOT_FOUND):
        asyncio.run(service.discover_policy("https://example.com"))


def test_service_blocks_unsafe_input_before_launching_browser(
    validator: UrlValidator,
) -> None:
    starter, *_ = _make_fake_playwright()
    service = PolicyDiscoveryService(validator=validator, playwright_starter=starter)

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(service.discover_policy("http://127.0.0.1:8080"))
    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        asyncio.run(service.discover_policy("file:///etc/passwd"))
    starter.assert_not_awaited()


def test_service_handles_navigation_failure_with_cleanup(validator: UrlValidator) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        goto_side_effect=TimeoutError("navigation timed out")
    )
    service = PolicyDiscoveryService(validator=validator, playwright_starter=starter)

    with pytest.raises(PolicyDiscoveryError, match=ERR_UNABLE_TO_DISCOVER):
        asyncio.run(service.discover_policy("https://example.com"))

    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_api_discover_endpoint_extension_parity(validator: UrlValidator) -> None:
    starter, *_ = _make_fake_playwright(
        links=[{"text": "Privacy Notice", "href": "https://legal.example.com/privacy-notice"}]
    )
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    app.state.policy_discovery_service = PolicyDiscoveryService(
        validator=validator,
        wait_ms=0,
        playwright_starter=starter,
    )

    with TestClient(app) as client:
        ok = client.get("/api/policy/discover", params={"url": "https://example.com"})
        assert ok.status_code == 200
        assert ok.json() == {"policyUrl": "https://legal.example.com/privacy-notice"}

        blocked = client.get("/api/policy/discover", params={"url": "http://127.0.0.1"})
        assert blocked.status_code == 400
        assert blocked.json() == {"detail": ERR_PRIVATE_NETWORK}

        missing_param = client.get("/api/policy/discover")
        assert missing_param.status_code == 422

    # Missing policy -> 400
    empty_starter, *_ = _make_fake_playwright(links=[])
    app.state.policy_discovery_service = PolicyDiscoveryService(
        validator=validator,
        wait_ms=0,
        playwright_starter=empty_starter,
    )
    with TestClient(app) as client:
        not_found = client.get("/api/policy/discover", params={"url": "https://example.com"})
        assert not_found.status_code == 400
        assert not_found.json() == {"detail": ERR_POLICY_NOT_FOUND}

    # Navigation failure -> 400
    fail_starter, *_ = _make_fake_playwright(goto_side_effect=RuntimeError("boom"))
    app.state.policy_discovery_service = PolicyDiscoveryService(
        validator=validator,
        wait_ms=0,
        playwright_starter=fail_starter,
    )
    with TestClient(app) as client:
        failed = client.get("/api/policy/discover", params={"url": "https://example.com"})
        assert failed.status_code == 400
        assert failed.json() == {"detail": ERR_UNABLE_TO_DISCOVER}


def test_reusable_langgraph_policy_discovery_tool(validator: UrlValidator) -> None:
    starter, *_ = _make_fake_playwright(
        links=[{"text": "Privacy Policy", "href": "/privacy"}]
    )
    service = PolicyDiscoveryService(
        validator=validator,
        wait_ms=0,
        playwright_starter=starter,
    )

    output = asyncio.run(run_policy_discovery_tool("https://example.com", service=service))
    assert output.to_payload()["policyUrl"] == "https://www.example.com/privacy"
    assert output.score == 15

    tool = build_policy_discovery_tool(service=service)
    assert tool.name == "discover_privacy_policy"
    payload = asyncio.run(tool.ainvoke({"url": "https://example.com"}))
    assert payload["policyUrl"] == "https://www.example.com/privacy"
