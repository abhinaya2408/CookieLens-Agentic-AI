"""Automated tests for Agentic Cookie Detection (Observe -> Decide -> Act -> Evaluate)."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.agents import (
    ACCESS_RESTRICTION_LIMITATION,
    ZERO_COOKIE_LIMITATION,
    CookieDetectionAgent,
    build_default_tool_registry,
    classify_scan_error,
    decide_detection_action,
)
from backend.services.cookie_detector import CookieDetector, CookieScanError
from backend.utils.url_validation import ERR_PRIVATE_NETWORK, UrlValidator


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com", "shop.example.com"}:
        return ["93.184.216.34"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(*, cookies: list[dict[str, Any]] | None = None, final_url="https://example.com/"):
    page = MagicMock()
    page.url = final_url
    page.goto = AsyncMock()
    page.wait_for_timeout = AsyncMock()
    page.on = MagicMock()
    page.close = AsyncMock()

    context = MagicMock()
    context.route = AsyncMock()
    context.new_page = AsyncMock(return_value=page)
    context.set_default_timeout = MagicMock()
    context.set_default_navigation_timeout = MagicMock()
    context.cookies = AsyncMock(return_value=cookies if cookies is not None else [])
    context.close = AsyncMock()

    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()

    chromium = MagicMock()
    chromium.launch = AsyncMock(return_value=browser)

    playwright = MagicMock()
    playwright.chromium = chromium
    playwright.stop = AsyncMock()

    return AsyncMock(return_value=playwright)


def test_successful_detection_and_redirect_observation_without_cookie_values(
    validator: UrlValidator,
) -> None:
    starter = _make_fake_playwright(
        cookies=[
            {
                "name": "AEC",
                "value": "SECRET_COOKIE_VAL",
                "domain": ".example.com",
                "path": "/",
                "expires": -1.0,
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ],
        final_url="https://www.example.com/home",
    )
    registry = build_default_tool_registry(
        cookie_detector=CookieDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        )
    )
    agent = CookieDetectionAgent(registry, validator=validator, max_retries=1)
    state = asyncio.run(agent.run("https://example.com"))

    assert state["completed_status"] == "success"
    assert state["attempt"] == 1
    assert state["redirected"] is True
    assert state["final_url"] == "https://www.example.com/home"
    assert len(state["cookies"]) == 1
    assert set(state["cookies"][0].keys()) == {
        "name",
        "domain",
        "path",
        "expires",
        "secure",
        "httpOnly",
        "sameSite",
    }
    assert "SECRET_COOKIE_VAL" not in repr(state)
    assert any("redirected" in note.lower() for note in state["limitations"])


def test_zero_cookies_retries_then_reports_honest_limitation(
    validator: UrlValidator,
) -> None:
    starter = _make_fake_playwright(cookies=[])
    registry = build_default_tool_registry(
        cookie_detector=CookieDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        )
    )
    agent = CookieDetectionAgent(registry, validator=validator, max_retries=1)
    state = asyncio.run(agent.run("https://example.com"))

    # Initial attempt + 1 bounded retry for potentially slow-loading site.
    assert state["attempt"] == 2
    assert state["completed_status"] == "partial_zero_cookies"
    assert state["cookies"] == []
    assert ZERO_COOKIE_LIMITATION in state["limitations"]


def test_timeout_and_temp_browser_failure_retry_then_succeed(
    validator: UrlValidator,
) -> None:
    calls = 0

    class FlakyDetector(CookieDetector):
        async def scan_cookies(self, url: str):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise CookieScanError("Navigation timed out")
            return await super().scan_cookies(url)

    starter = _make_fake_playwright(
        cookies=[
            {
                "name": "_ga",
                "value": "GA_SECRET",
                "domain": ".example.com",
                "path": "/",
                "expires": 1893456000.0,
                "secure": False,
                "httpOnly": False,
                "sameSite": "Lax",
            }
        ]
    )
    registry = build_default_tool_registry(
        cookie_detector=FlakyDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        )
    )
    agent = CookieDetectionAgent(registry, validator=validator, max_retries=1)
    state = asyncio.run(agent.run("https://example.com"))

    assert calls == 2
    assert state["completed_status"] == "success"
    assert state["observations"][0]["error_kind"] == "timeout"
    assert state["observations"][1]["cookie_count"] == 1


def test_access_restriction_does_not_retry_or_bypass(validator: UrlValidator) -> None:
    calls = 0

    class BlockedDetector(CookieDetector):
        async def scan_cookies(self, url: str):
            nonlocal calls
            calls += 1
            raise CookieScanError("HTTP 403 Forbidden - CAPTCHA challenge detected")

    registry = build_default_tool_registry(
        cookie_detector=BlockedDetector(validator=validator, wait_ms=0)
    )
    agent = CookieDetectionAgent(registry, validator=validator, max_retries=2)
    state = asyncio.run(agent.run("https://example.com"))

    # Stops immediately without retrying or attempting to bypass.
    assert calls == 1
    assert state["completed_status"] == "access_restricted"
    assert state["cookies"] == []
    assert ACCESS_RESTRICTION_LIMITATION in state["limitations"]


def test_invalid_url_and_deadline_abort_cleanly(validator: UrlValidator) -> None:
    starter = _make_fake_playwright()
    registry = build_default_tool_registry(
        cookie_detector=CookieDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        )
    )
    agent = CookieDetectionAgent(registry, validator=validator, max_retries=2)
    bad = asyncio.run(agent.run("http://127.0.0.1:8080"))
    assert bad["completed_status"] == "failed"
    assert bad["error_kind"] == "invalid_url"
    assert ERR_PRIVATE_NETWORK in bad["last_error"]
    starter.assert_not_awaited()

    expired = CookieDetectionAgent(
        registry,
        validator=validator,
        max_retries=2,
        deadline_seconds=0.0,
    )
    timeout_state = asyncio.run(expired.run("https://example.com"))
    assert timeout_state["completed_status"] == "failed"
    assert "deadline" in timeout_state["last_error"].lower()


def test_decide_detection_action_branching() -> None:
    now = time.monotonic()
    assert decide_detection_action({"attempt": 0}) == "scan_standard"
    assert (
        decide_detection_action(
            {"attempt": 1, "max_retries": 1, "error_kind": "invalid_url", "started_at": now, "deadline_seconds": 60}
        )
        == "abort_error"
    )
    assert (
        decide_detection_action(
            {"attempt": 1, "max_retries": 1, "error_kind": "access_restricted", "started_at": now, "deadline_seconds": 60}
        )
        == "finish_with_limitations"
    )
    assert (
        decide_detection_action(
            {"attempt": 1, "max_retries": 1, "last_error": "timeout", "error_kind": "timeout", "started_at": now, "deadline_seconds": 60}
        )
        == "retry_extended_wait"
    )
    assert (
        decide_detection_action(
            {"attempt": 2, "max_retries": 1, "last_error": "timeout", "error_kind": "timeout", "started_at": now, "deadline_seconds": 60}
        )
        == "abort_error"
    )
    assert (
        decide_detection_action(
            {"attempt": 1, "max_retries": 1, "cookies": [], "blocked_requests": 0, "started_at": now, "deadline_seconds": 60}
        )
        == "retry_extended_wait"
    )
    assert (
        decide_detection_action(
            {"attempt": 1, "max_retries": 1, "cookies": [], "blocked_requests": 2, "started_at": now, "deadline_seconds": 60}
        )
        == "finish_with_limitations"
    )
    assert (
        decide_detection_action(
            {"attempt": 1, "cookies": [{"name": "AEC"}], "started_at": now, "deadline_seconds": 60}
        )
        == "finish_success"
    )
    assert classify_scan_error("Unable to scan the website") == "transient_browser"
