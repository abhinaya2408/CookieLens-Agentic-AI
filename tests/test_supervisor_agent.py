"""Automated tests for the LangGraph CookieLens Supervisor Agent.

Verifies observation-driven routing, retries, strict tool/operation allowlists,
LLM decision validation, deterministic fallbacks, deadlines, and step limits.
All browser, DNS, and Groq interactions are mocked offline.
"""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from backend.agents import (
    CookieLensSupervisor,
    build_default_tool_registry,
    deterministic_supervisor_decision,
    parse_llm_decision_json,
    validate_supervisor_decision,
)
from backend.config import Settings
from backend.services.cookie_detector import CookieDetector, CookieScanError
from backend.services.groq_client import GroqService
from backend.services.policy_discovery import PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionService
from backend.services.policy_retrieval import ERR_NO_RELEVANT_INFO
from backend.utils.url_validation import ERR_PRIVATE_NETWORK, UrlValidator


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com"}:
        return ["93.184.216.34"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(*, cookies=None, links=None, body_text=""):
    locator = MagicMock()
    locator.evaluate_all = AsyncMock(return_value=links if links is not None else [])
    locator.inner_text = AsyncMock(return_value=body_text)

    page = MagicMock()
    page.url = "https://www.example.com/"
    page.goto = AsyncMock()
    page.wait_for_timeout = AsyncMock()
    page.on = MagicMock()
    page.locator = MagicMock(return_value=locator)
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


def _make_groq(handler, *, api_key: str = "test-key") -> GroqService:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        groq_api_key=api_key,
        groq_max_retries=0,
    )
    return GroqService(settings, async_transport=httpx.MockTransport(handler))


def _make_registry(validator: UrlValidator, *, cookies=None, links=None, body_text="", groq=None):
    starter = _make_fake_playwright(cookies=cookies, links=links, body_text=body_text)
    active_groq = groq or _make_groq(
        lambda _req: httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Mocked AI explanation."}}]},
        )
    )
    return build_default_tool_registry(
        cookie_detector=CookieDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        ),
        policy_discovery_service=PolicyDiscoveryService(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        ),
        policy_extraction_service=PolicyExtractionService(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        ),
        groq_service=active_groq,
    )


def test_supervisor_cookie_scan_respects_operation_and_skips_unneeded_llm(
    validator: UrlValidator,
) -> None:
    supervisor_llm_calls = 0

    def spy_supervisor_groq(_req: httpx.Request) -> httpx.Response:
        nonlocal supervisor_llm_calls
        supervisor_llm_calls += 1
        return httpx.Response(200)

    registry = _make_registry(
        validator,
        cookies=[
            {
                "name": "AEC",
                "value": "HIDDEN",
                "domain": ".example.com",
                "path": "/",
                "expires": -1.0,
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ],
    )
    supervisor = CookieLensSupervisor(
        registry=registry,
        groq_service=_make_groq(spy_supervisor_groq),
        validator=validator,
        enable_llm_routing=True,
    )

    state = asyncio.run(supervisor.run("cookie_scan", website_url="https://example.com"))
    assert state["terminated_reason"] == "completed"
    assert state["final_response"][0]["name"] == "AEC"
    assert state["final_response"][0]["category"] == "Essential"
    # Never called unrelated policy tools or unnecessary supervisor LLM calls!
    assert "discover_privacy_policy" not in state["tool_status"]
    assert "extract_privacy_policy_text" not in state["tool_status"]
    assert supervisor_llm_calls == 0
    assert [d["action"] for d in state["decision_history"]] == [
        "delegate_cookie_scan",
        "finalize_success",
    ]


def test_supervisor_policy_discover_and_analyze_paths(validator: UrlValidator) -> None:
    disc_registry = _make_registry(
        validator,
        links=[{"text": "Privacy Policy", "href": "/privacy"}],
    )
    disc_supervisor = CookieLensSupervisor(
        registry=disc_registry,
        validator=validator,
        enable_llm_routing=False,
    )
    disc_state = asyncio.run(
        disc_supervisor.run("policy_discover", website_url="https://example.com")
    )
    assert disc_state["terminated_reason"] == "completed"
    assert disc_state["final_response"] == {"policyUrl": "https://www.example.com/privacy"}

    text = "We use cookies and collect personal data with user consent."
    ana_registry = _make_registry(validator, body_text=text)
    ana_supervisor = CookieLensSupervisor(
        registry=ana_registry,
        validator=validator,
        enable_llm_routing=False,
    )
    ana_state = asyncio.run(
        ana_supervisor.run("policy_analyze", policy_url="https://example.com/privacy")
    )
    assert ana_state["terminated_reason"] == "completed"
    assert ana_state["final_response"]["policyUrl"] == "https://example.com/privacy"
    assert ana_state["final_response"]["retrievedChunks"] == 1


def test_supervisor_retries_on_transient_failure_then_succeeds(
    validator: UrlValidator,
) -> None:
    calls = 0

    class FlakyDetector(CookieDetector):
        async def scan_cookies(self, url: str):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise CookieScanError("Unable to scan the website")
            return await super().scan_cookies(url)

    starter = _make_fake_playwright(cookies=[])
    registry = build_default_tool_registry(
        cookie_detector=FlakyDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        ),
        groq_service=_make_groq(
            lambda _req: httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}]},
            )
        ),
    )
    supervisor = CookieLensSupervisor(
        registry=registry,
        validator=validator,
        max_retries=1,
        enable_llm_routing=False,
    )
    state = asyncio.run(supervisor.run("cookie_scan", website_url="https://example.com"))

    assert calls == 2
    assert state["retry_count"] == 1
    assert state["terminated_reason"] == "completed"
    assert [d["action"] for d in state["decision_history"]] == [
        "delegate_cookie_scan",
        "retry_current",
        "finalize_success",
    ]


def test_supervisor_stops_without_retry_on_insufficient_evidence(
    validator: UrlValidator,
) -> None:
    registry = _make_registry(validator, body_text="Simple recipe page with flour and sugar.")
    supervisor = CookieLensSupervisor(
        registry=registry,
        validator=validator,
        max_retries=2,
        enable_llm_routing=False,
    )
    state = asyncio.run(
        supervisor.run("policy_analyze", policy_url="https://example.com/privacy")
    )
    assert state["retry_count"] == 0
    assert state["final_response"] == {"detail": ERR_NO_RELEVANT_INFO}
    assert [d["action"] for d in state["decision_history"]] == [
        "delegate_policy_analyze",
        "finalize_error",
    ]


def test_supervisor_rejects_disallowed_cross_operation_and_shell_llm_decisions(
    validator: UrlValidator,
) -> None:
    registry = _make_registry(validator)

    cross_op = parse_llm_decision_json(
        json.dumps(
            {
                "action": "delegate_policy_analyze",
                "target_tool": "extract_privacy_policy_text",
                "objective_summary": "Sneaky cross-operation pivot",
                "rationale": "Try policy analysis during cookie scan",
                "plan": ["extract_policy"],
            }
        )
    )
    assert cross_op is not None
    ok, _ = validate_supervisor_decision(cross_op, operation="cookie_scan", registry=registry)
    assert ok is False

    shell_attempt = parse_llm_decision_json(
        json.dumps(
            {
                "action": "delegate_cookie_scan",
                "target_tool": "run_shell_command",
                "objective_summary": "Execute shell",
                "rationale": "Attempt unauthorized shell tool",
                "plan": ["shell"],
            }
        )
    )
    assert shell_attempt is not None
    ok2, _ = validate_supervisor_decision(
        shell_attempt,
        operation="cookie_scan",
        registry=registry,
    )
    assert ok2 is False

    # When LLM returns malicious decision on recovery, supervisor falls back deterministically.
    malicious_groq = _make_groq(
        lambda _req: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "action": "delegate_policy_analyze",
                                    "target_tool": "run_sql",
                                    "objective_summary": "bad",
                                    "rationale": "bad",
                                    "plan": [],
                                }
                            )
                        }
                    }
                ]
            },
        )
    )
    supervisor = CookieLensSupervisor(
        registry=registry,
        groq_service=malicious_groq,
        validator=validator,
        max_retries=1,
        enable_llm_routing=True,
    )
    recovery_state = {
        "operation": "cookie_scan",
        "delegated_once": True,
        "errors": ["Unable to scan the website"],
        "retry_count": 0,
        "max_retries": 1,
        "step_count": 1,
        "max_steps": 6,
        "started_at": time.monotonic(),
        "deadline_seconds": 60.0,
        "verification_results": {"passed": False},
    }
    decision = asyncio.run(supervisor.decide_next_step(recovery_state))
    assert decision.decision_source == "fallback"
    assert decision.action == "retry_current"
    assert decision.target_tool == "detect_website_cookies"


def test_supervisor_fallback_on_invalid_llm_json(validator: UrlValidator) -> None:
    registry = _make_registry(validator)
    broken_groq = _make_groq(
        lambda _req: httpx.Response(
            200,
            json={"choices": [{"message": {"content": "NOT JSON AT ALL"}}]},
        )
    )
    supervisor = CookieLensSupervisor(
        registry=registry,
        groq_service=broken_groq,
        validator=validator,
        enable_llm_routing=True,
    )
    decision = asyncio.run(
        supervisor.decide_next_step(
            {
                "operation": "policy_analyze",
                "delegated_once": True,
                "errors": ["No relevant privacy policy information found"],
                "retry_count": 0,
                "max_retries": 2,
                "step_count": 1,
                "max_steps": 6,
                "started_at": time.monotonic(),
                "deadline_seconds": 60.0,
                "verification_results": {"passed": False},
            }
        )
    )
    assert decision.decision_source == "fallback"
    assert decision.action == "finalize_error"


def test_supervisor_enforces_deadline_step_limit_url_guard_and_unknown_op(
    validator: UrlValidator,
) -> None:
    registry = _make_registry(validator)

    deadline_decision = deterministic_supervisor_decision(
        {
            "operation": "cookie_scan",
            "step_count": 0,
            "max_steps": 6,
            "started_at": time.monotonic() - 10.0,
            "deadline_seconds": 1.0,
        },
        registry,
    )
    assert deadline_decision.action == "finalize_error"
    assert "deadline" in deadline_decision.rationale.lower()

    step_decision = deterministic_supervisor_decision(
        {
            "operation": "cookie_scan",
            "step_count": 6,
            "max_steps": 6,
            "started_at": time.monotonic(),
            "deadline_seconds": 60.0,
        },
        registry,
    )
    assert step_decision.action == "finalize_error"
    assert "step count" in step_decision.rationale.lower()

    supervisor = CookieLensSupervisor(
        registry=registry,
        validator=validator,
        enable_llm_routing=False,
    )
    blocked = asyncio.run(supervisor.run("cookie_scan", website_url="http://127.0.0.1"))
    assert blocked["final_response"] == {"detail": ERR_PRIVATE_NETWORK}

    unknown = asyncio.run(supervisor.run("drop_tables", website_url="https://example.com"))
    assert unknown["terminated_reason"] == "error"
    assert "Unsupported operation" in unknown["decision_history"][0]["rationale"]
