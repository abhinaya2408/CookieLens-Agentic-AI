"""Automated tests for Playwright cookie detection and the reusable LangGraph tool.

All Playwright interactions and DNS resolutions are mocked offline.
No live browser launch, network request, or private network scan occurs.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from backend.services.cookie_detector import (
    DEFAULT_POST_LOAD_WAIT_MS,
    ERR_UNABLE_TO_SCAN,
    SESSION_COOKIE_EXPIRES,
    CookieDetector,
    CookieScanError,
    RawCookieMetadata,
    detect_cookies,
    sanitize_raw_cookie,
)
from backend.tools.cookie_detection_tool import (
    build_cookie_detection_tool,
    run_cookie_detection_tool,
)
from backend.utils.browser_security import BrowserSecurityPolicy
from backend.utils.url_validation import (
    ERR_PRIVATE_NETWORK,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
)


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com"}:
        return ["93.184.216.34"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(
    *,
    cookies: list[dict[str, Any]] | None = None,
    final_url: str = "https://www.example.com/",
    goto_side_effect: Exception | None = None,
    cookies_side_effect: Exception | None = None,
):
    page = MagicMock()
    page.url = final_url
    page.goto = AsyncMock(side_effect=goto_side_effect)
    page.wait_for_timeout = AsyncMock()
    page.on = MagicMock()
    page.close = AsyncMock()

    context = MagicMock()
    context.route = AsyncMock()
    context.new_page = AsyncMock(return_value=page)
    context.set_default_timeout = MagicMock()
    context.set_default_navigation_timeout = MagicMock()
    context.cookies = AsyncMock(
        return_value=cookies if cookies is not None else [],
        side_effect=cookies_side_effect,
    )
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


def test_detect_cookies_preserves_metadata_strips_values_and_logs_safely(
    validator: UrlValidator,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_session_val = "SECRET-SESSION-TOKEN-12345"
    secret_ad_val = "SECRET-AD-TRACKER-99999"
    raw_cookies = [
        {
            "name": "sessionid",
            "value": secret_session_val,
            "domain": "www.example.com",
            "path": "/",
            "expires": -1,
            "secure": True,
            "httpOnly": True,
            "sameSite": "Lax",
        },
        {
            "name": "NID",
            "value": secret_ad_val,
            "domain": ".example.com",
            "path": "/",
            "expires": 1893456000.5,
            "secure": True,
            "httpOnly": False,
            "sameSite": "None",
        },
        {
            "name": "prefs",
            "value": "SHOULD_NOT_APPEAR",
            "domain": "example.com",
            "path": "/app",
            "expires": None,
            "secure": False,
            "httpOnly": False,
            "sameSite": None,
        },
    ]
    starter, playwright, browser, context, page = _make_fake_playwright(
        cookies=raw_cookies,
        final_url="https://www.example.com/landing",
    )

    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(
            detect_cookies(
                "https://example.com",
                validator=validator,
                policy=BrowserSecurityPolicy(navigation_timeout_ms=10000),
                playwright_starter=starter,
            )
        )

    assert result.requested_url == "https://example.com"
    assert result.final_url == "https://www.example.com/landing"
    assert len(result.cookies) == 3

    # Actual cookie values must be removed in-place immediately upon extraction.
    assert all("value" not in raw for raw in raw_cookies)

    # Exact camelCase field names, types, and session expiration representation.
    first = result.cookies[0].to_api_dict()
    assert first == {
        "name": "sessionid",
        "domain": "www.example.com",
        "path": "/",
        "expires": SESSION_COOKIE_EXPIRES,
        "secure": True,
        "httpOnly": True,
        "sameSite": "LAX",
    }
    assert isinstance(first["expires"], float)
    assert isinstance(first["secure"], bool)
    assert isinstance(first["httpOnly"], bool)

    second = result.cookies[1].to_api_dict()
    assert second["expires"] == 1893456000.5
    assert second["sameSite"] == "NONE"

    third = result.cookies[2].to_api_dict()
    assert third["expires"] == SESSION_COOKIE_EXPIRES
    assert third["sameSite"] == "null"

    # Never present in serialized output or logs.
    serialized = json.dumps(result.model_dump(by_alias=True))
    assert secret_session_val not in serialized
    assert secret_ad_val not in serialized
    assert "SHOULD_NOT_APPEAR" not in serialized
    assert '"value"' not in serialized
    assert secret_session_val not in caplog.text
    assert secret_ad_val not in caplog.text

    # Browser hardening & wait behavior preserved.
    context_kwargs = browser.new_context.call_args.kwargs
    assert context_kwargs["service_workers"] == "block"
    assert context_kwargs["accept_downloads"] is False
    context.route.assert_awaited_once()
    page.wait_for_timeout.assert_awaited_once_with(DEFAULT_POST_LOAD_WAIT_MS)
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_raw_cookie_metadata_forbids_value_field() -> None:
    with pytest.raises(ValidationError):
        RawCookieMetadata(
            name="sid",
            domain="example.com",
            value="must-not-be-accepted",
        )


def test_sanitize_raw_cookie_normalizes_same_site_and_negative_expiry() -> None:
    cookie = sanitize_raw_cookie(
        {
            "name": "csrf",
            "value": "secret",
            "domain": "example.com",
            "path": "",
            "expires": -5,
            "secure": 1,
            "httpOnly": 0,
            "sameSite": "Strict",
        }
    )
    assert cookie.to_api_dict() == {
        "name": "csrf",
        "domain": "example.com",
        "path": "/",
        "expires": -1.0,
        "secure": True,
        "httpOnly": False,
        "sameSite": "STRICT",
    }

    edge = sanitize_raw_cookie(
        {
            "name": None,
            "domain": None,
            "path": None,
            "expires": float("nan"),
        }
    )
    assert edge.name == ""
    assert edge.domain == ""
    assert edge.path == "/"
    assert edge.expires == -1.0
    assert sanitize_raw_cookie({"name": "a", "domain": "b", "expires": float("inf")}).expires == -1.0


def test_detect_cookies_handles_empty_cookie_list(validator: UrlValidator) -> None:
    starter, *_ = _make_fake_playwright(cookies=[], final_url="https://example.com")
    result = asyncio.run(
        detect_cookies(
            "https://example.com",
            validator=validator,
            playwright_starter=starter,
        )
    )
    assert result.cookies == []
    assert result.final_url == "https://example.com"


def test_detect_cookies_rejects_unsafe_url_before_launching_browser(
    validator: UrlValidator,
) -> None:
    starter, *_ = _make_fake_playwright()

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(
            detect_cookies(
                "http://127.0.0.1:8080",
                validator=validator,
                playwright_starter=starter,
            )
        )
    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        asyncio.run(
            detect_cookies(
                "file:///etc/passwd",
                validator=validator,
                playwright_starter=starter,
            )
        )
    starter.assert_not_awaited()


def test_detect_cookies_handles_timeout_and_failure_with_cleanup(
    validator: UrlValidator,
) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        goto_side_effect=TimeoutError("Timed out")
    )
    with pytest.raises(CookieScanError, match=ERR_UNABLE_TO_SCAN):
        asyncio.run(
            detect_cookies(
                "https://example.com",
                validator=validator,
                playwright_starter=starter,
            )
        )
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()

    starter2, playwright2, browser2, context2, page2 = _make_fake_playwright(
        cookies_side_effect=RuntimeError("browser crashed")
    )
    with pytest.raises(CookieScanError, match=ERR_UNABLE_TO_SCAN):
        asyncio.run(
            detect_cookies(
                "https://example.com",
                validator=validator,
                playwright_starter=starter2,
            )
        )
    page2.close.assert_awaited_once()
    context2.close.assert_awaited_once()
    browser2.close.assert_awaited_once()
    playwright2.stop.assert_awaited_once()


def test_reusable_langgraph_cookie_detection_tool(validator: UrlValidator) -> None:
    starter, *_ = _make_fake_playwright(
        cookies=[
            {
                "name": "_ga",
                "value": "GA1.1.SECRET",
                "domain": ".example.com",
                "path": "/",
                "expires": 1893456000,
                "secure": False,
                "httpOnly": False,
                "sameSite": "Lax",
            }
        ],
        final_url="https://www.example.com/",
    )
    detector = CookieDetector(
        validator=validator,
        wait_ms=0,
        playwright_starter=starter,
    )

    output = asyncio.run(run_cookie_detection_tool("https://example.com", detector=detector))
    assert output.cookie_count == 1
    assert output.final_url == "https://www.example.com/"
    assert "value" not in output.to_payload()["cookies"][0]

    tool = build_cookie_detection_tool(detector=detector)
    assert tool.name == "detect_website_cookies"
    payload = asyncio.run(tool.ainvoke({"url": "https://example.com"}))
    assert payload["cookieCount"] == 1
    assert payload["cookies"][0] == {
        "name": "_ga",
        "domain": ".example.com",
        "path": "/",
        "expires": 1893456000.0,
        "secure": False,
        "httpOnly": False,
        "sameSite": "LAX",
    }
    assert "GA1.1.SECRET" not in json.dumps(payload)
