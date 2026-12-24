"""Automated tests for privacy policy visible text extraction.

Uses mocked Playwright objects so no live browser launch or private network scan occurs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.services.policy_extraction import (
    DEFAULT_EXTRACTION_WAIT_MS,
    ERR_POLICY_TEXT_NOT_FOUND,
    ERR_UNABLE_TO_EXTRACT,
    PolicyExtractionError,
    PolicyExtractionService,
    extract_policy,
)
from backend.tools.policy_tools import (
    build_policy_extraction_tool,
    run_policy_extraction_tool,
)
from backend.utils.url_validation import (
    ERR_PRIVATE_NETWORK,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
)


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "policies.example.com"}:
        return ["93.184.216.34"]
    if host == "internal.example.com":
        return ["10.0.0.9"]
    raise OSError("DNS lookup failed")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(
    *,
    body_text: Any = "",
    final_url: str = "https://policies.example.com/privacy",
    goto_side_effect: Exception | None = None,
    inner_text_side_effect: Exception | None = None,
):
    locator = MagicMock()
    locator.inner_text = AsyncMock(
        return_value=body_text,
        side_effect=inner_text_side_effect,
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


def test_extracts_visible_text_counts_chars_marks_untrusted_and_does_not_log_content(
    validator: UrlValidator,
    caplog: pytest.LogCaptureFixture,
) -> None:
    policy_text = (
        "Privacy Policy\n"
        "We collect cookies and personal information for analytics.\x00\n"
        "Sensitive-marker-phrase-should-never-be-logged."
    )
    expected_clean = policy_text.replace("\x00", "")
    starter, playwright, browser, context, page = _make_fake_playwright(
        body_text=policy_text,
        final_url="https://policies.example.com/privacy?lang=en",
    )
    service = PolicyExtractionService(validator=validator, playwright_starter=starter)

    with caplog.at_level(logging.INFO, logger="cookielens.policy_extraction"):
        result = asyncio.run(service.extract_policy_details("https://example.com/privacy"))

    assert result.text == expected_clean
    assert result.total_characters == len(expected_clean)
    assert result.truncated is False
    assert result.untrusted_data is True
    assert result.final_url == "https://policies.example.com/privacy?lang=en"
    assert result.to_metadata_dict()["totalCharacters"] == len(expected_clean)

    # Logs must report character count only — never raw policy content.
    assert f"Policy characters extracted: {len(expected_clean)}" in caplog.text
    assert "Sensitive-marker-phrase-should-never-be-logged" not in caplog.text

    # Browser hardening & original 3000ms JS-render wait preserved.
    context_kwargs = browser.new_context.call_args.kwargs
    assert context_kwargs["service_workers"] == "block"
    assert context_kwargs["accept_downloads"] is False
    context.route.assert_awaited_once()
    page.locator.assert_called_once_with("body")
    page.wait_for_timeout.assert_awaited_once_with(DEFAULT_EXTRACTION_WAIT_MS)
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_truncates_oversized_policy_text_safely(validator: UrlValidator) -> None:
    huge_text = "A" * 150
    starter, *_ = _make_fake_playwright(body_text=huge_text)
    service = PolicyExtractionService(
        validator=validator,
        wait_ms=0,
        max_characters=100,
        playwright_starter=starter,
    )

    result = asyncio.run(service.extract_policy_details("https://example.com/privacy"))
    assert result.total_characters == 100
    assert result.truncated is True
    assert len(result.text) == 100


@pytest.mark.parametrize("body_text", ["", "   \n\t  ", None])
def test_empty_or_missing_policy_text_raises_specific_error(
    validator: UrlValidator,
    body_text: Any,
) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(body_text=body_text)

    with pytest.raises(PolicyExtractionError, match=ERR_POLICY_TEXT_NOT_FOUND):
        asyncio.run(
            extract_policy(
                "https://example.com/privacy",
                validator=validator,
                wait_ms=0,
                playwright_starter=starter,
            )
        )

    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_rejects_invalid_and_private_urls_before_launching_browser(
    validator: UrlValidator,
) -> None:
    starter, *_ = _make_fake_playwright()
    service = PolicyExtractionService(validator=validator, playwright_starter=starter)

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(service.extract_policy("http://127.0.0.1/privacy"))
    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        asyncio.run(service.extract_policy("file:///etc/passwd"))
    starter.assert_not_awaited()


def test_final_url_redirecting_to_private_host_is_rejected(
    validator: UrlValidator,
) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        body_text="Internal secret page",
        final_url="https://internal.example.com/privacy",
    )
    service = PolicyExtractionService(validator=validator, wait_ms=0, playwright_starter=starter)

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(service.extract_policy("https://example.com/privacy"))

    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_timeout_and_inaccessible_page_return_safe_error_with_cleanup(
    validator: UrlValidator,
) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        goto_side_effect=TimeoutError("Timed out")
    )
    with pytest.raises(PolicyExtractionError, match=ERR_UNABLE_TO_EXTRACT):
        asyncio.run(
            extract_policy(
                "https://example.com/privacy",
                validator=validator,
                wait_ms=0,
                playwright_starter=starter,
            )
        )
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()

    starter2, playwright2, browser2, context2, page2 = _make_fake_playwright(
        inner_text_side_effect=RuntimeError("target closed")
    )
    with pytest.raises(PolicyExtractionError, match=ERR_UNABLE_TO_EXTRACT):
        asyncio.run(
            extract_policy(
                "https://example.com/privacy",
                validator=validator,
                wait_ms=0,
                playwright_starter=starter2,
            )
        )
    page2.close.assert_awaited_once()
    context2.close.assert_awaited_once()
    browser2.close.assert_awaited_once()
    playwright2.stop.assert_awaited_once()


def test_reusable_langgraph_policy_extraction_tool(validator: UrlValidator) -> None:
    sample = "We use essential and analytics cookies to improve our service."
    starter, *_ = _make_fake_playwright(body_text=sample)
    service = PolicyExtractionService(validator=validator, wait_ms=0, playwright_starter=starter)

    output = asyncio.run(run_policy_extraction_tool("https://example.com/privacy", service=service))
    assert output.total_characters == len(sample)
    assert output.untrusted_data is True

    tool = build_policy_extraction_tool(service=service)
    assert tool.name == "extract_privacy_policy_text"
    payload = asyncio.run(tool.ainvoke({"url": "https://example.com/privacy"}))
    assert payload["totalCharacters"] == len(sample)
    assert payload["text"] == sample
    assert payload["untrustedData"] is True
