"""Automated tests for LangGraph agent state, permissions, routing, and termination.

All browser, DNS, and Groq interactions are mocked offline.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from backend.agents import (
    FORBIDDEN_STATE_KEYS,
    WORKFLOW_TOOL_PERMISSIONS,
    CookieLensToolRegistry,
    ToolPermissionError,
    build_default_tool_registry,
    create_initial_state,
    sanitize_state_cookies,
    state_contains_forbidden_keys,
)
from backend.config import Settings
from backend.services.cookie_detector import CookieDetector
from backend.services.groq_client import MSG_POLICY_TEMP_UNAVAILABLE, GroqService
from backend.services.policy_discovery import PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionService
from backend.services.policy_retrieval import ERR_NO_RELEVANT_INFO
from backend.services.privacy_risk import PrivacyRiskService
from backend.utils.url_validation import ERR_PRIVATE_NETWORK, UrlValidator
from backend.workflows import get_graph_mermaid, run_cookielens_workflow

FIXED_NOW = 1_766_000_000


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com", "policies.example.com"}:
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


def _make_registry(
    validator: UrlValidator,
    *,
    cookies=None,
    links=None,
    body_text="",
    groq_handler=None,
) -> CookieLensToolRegistry:
    starter = _make_fake_playwright(cookies=cookies, links=links, body_text=body_text)
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        groq_api_key="test-groq-key",
        groq_max_retries=0,
    )
    transport = httpx.MockTransport(
        groq_handler
        or (
            lambda _req: httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Mocked AI output."}}]},
            )
        )
    )
    return build_default_tool_registry(
        cookie_detector=CookieDetector(
            validator=validator,
            wait_ms=0,
            playwright_starter=starter,
        ),
        privacy_risk_service=PrivacyRiskService(clock=lambda: float(FIXED_NOW)),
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
        groq_service=GroqService(settings, async_transport=transport),
    )


def test_tool_registry_enforces_strict_permissions_and_excludes_history_crud(
    validator: UrlValidator,
) -> None:
    registry = _make_registry(validator)
    tools = registry.list_tools()

    assert len(tools) == 10
    # History CRUD must stay outside LLM/agent tool permissions.
    assert not any("history" in name or "delete" in name for name in tools)
    assert "history" not in WORKFLOW_TOOL_PERMISSIONS

    # Cross-workflow invocations must be blocked.
    with pytest.raises(ToolPermissionError):
        asyncio.run(
            registry.execute_tool(
                "policy_discover",
                "detect_website_cookies",
                {"url": "https://example.com"},
            )
        )
    with pytest.raises(ToolPermissionError):
        asyncio.run(
            registry.execute_tool(
                "cookie_scan",
                "extract_privacy_policy_text",
                {"url": "https://example.com/privacy"},
            )
        )
    with pytest.raises(ToolPermissionError):
        asyncio.run(
            registry.execute_tool(
                "policy_analyze",
                "recommend_cookie_action",
                {"category": "Advertising", "riskScore": 50},
            )
        )


def test_state_sanitizer_strips_forbidden_keys_and_values() -> None:
    dirty = [
        {
            "name": "sid",
            "domain": ".example.com",
            "value": "SECRET_VAL",
            "password": "PW",
            "groq_api_key": "KEY",
            "db_password": "DBPW",
        }
    ]
    assert state_contains_forbidden_keys(dirty) is True

    cleaned = sanitize_state_cookies(dirty)
    assert state_contains_forbidden_keys(cleaned) is False
    for key in FORBIDDEN_STATE_KEYS:
        assert key not in cleaned[0]

    initial = create_initial_state("cookie_scan", website_url="https://example.com")
    assert initial["cookie_metadata"] == []
    assert initial["errors"] == []


def test_cookie_scan_workflow_full_path_and_exact_contract(validator: UrlValidator) -> None:
    registry = _make_registry(
        validator,
        cookies=[
            {
                "name": "NID",
                "value": "NEVER_IN_STATE",
                "domain": ".example.com",
                "path": "/",
                "expires": -1.0,
                "secure": True,
                "httpOnly": True,
                "sameSite": "None",
            }
        ],
    )

    final_state = asyncio.run(
        run_cookielens_workflow(
            "cookie_scan",
            website_url="https://example.com",
            registry=registry,
            validator=validator,
        )
    )

    assert final_state["terminated_reason"] == "completed"
    assert final_state["verification_results"]["passed"] is True
    assert final_state["verification_results"]["noForbiddenKeys"] is True
    assert "NEVER_IN_STATE" not in repr(final_state)

    items = final_state["final_response"]
    assert len(items) == 1
    assert set(items[0].keys()) == {
        "name",
        "domain",
        "path",
        "expires",
        "secure",
        "httpOnly",
        "sameSite",
        "category",
        "party",
        "aiExplanation",
        "riskScore",
        "riskLevel",
        "recommendation",
        "recommendationReason",
    }
    assert items[0]["category"] == "Advertising"
    assert items[0]["party"] == "First-party"
    # 40 (Advertising) + 10 (SameSite=NONE) = 50 -> Medium -> Reject
    assert items[0]["riskScore"] == 50
    assert items[0]["riskLevel"] == "Medium"
    assert items[0]["recommendation"] == "Reject"
    assert items[0]["aiExplanation"] == "Mocked AI output."


def test_cookie_scan_empty_list_terminates_cleanly(validator: UrlValidator) -> None:
    registry = _make_registry(validator, cookies=[])
    final_state = asyncio.run(
        run_cookielens_workflow(
            "cookie_scan",
            website_url="https://example.com",
            registry=registry,
            validator=validator,
        )
    )
    assert final_state["terminated_reason"] == "completed"
    assert final_state["final_response"] == []
    assert final_state["tool_status"]["explain_cookie_metadata"] == "skipped"
    assert any("No cookies" in w for w in final_state["warnings"])


def test_policy_discover_workflow_path(validator: UrlValidator) -> None:
    registry = _make_registry(
        validator,
        links=[{"text": "Privacy Policy", "href": "/privacy"}],
    )
    final_state = asyncio.run(
        run_cookielens_workflow(
            "policy_discover",
            website_url="https://example.com",
            registry=registry,
            validator=validator,
        )
    )
    assert final_state["terminated_reason"] == "completed"
    assert final_state["final_response"] == {"policyUrl": "https://www.example.com/privacy"}
    assert final_state["verification_results"]["passed"] is True


def test_policy_analyze_workflow_path_and_insufficient_evidence(
    validator: UrlValidator,
) -> None:
    text = "We use cookies and collect personal data with consent."
    registry = _make_registry(validator, body_text=text)
    final_state = asyncio.run(
        run_cookielens_workflow(
            "policy_analyze",
            policy_url="https://example.com/privacy",
            registry=registry,
            validator=validator,
        )
    )
    assert final_state["terminated_reason"] == "completed"
    assert final_state["final_response"] == {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": len(text),
        "retrievedChunks": 1,
        "analysis": "Mocked AI output.",
        "evidence": [text],
    }

    # Insufficient evidence must route to finalize_error and never call Groq.
    groq_called = False

    def spy_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal groq_called
        groq_called = True
        return httpx.Response(200)

    empty_registry = _make_registry(
        validator,
        body_text="Bakery menu with croissants and coffee.",
        groq_handler=spy_handler,
    )
    err_state = asyncio.run(
        run_cookielens_workflow(
            "policy_analyze",
            policy_url="https://example.com/privacy",
            registry=empty_registry,
            validator=validator,
        )
    )
    assert err_state["terminated_reason"] == "insufficient_evidence"
    assert err_state["final_response"] == {"detail": ERR_NO_RELEVANT_INFO}
    assert groq_called is False


def test_invalid_url_and_unknown_operation_route_to_finalize_error(
    validator: UrlValidator,
) -> None:
    registry = _make_registry(validator)
    bad_url_state = asyncio.run(
        run_cookielens_workflow(
            "cookie_scan",
            website_url="http://127.0.0.1:8080",
            registry=registry,
            validator=validator,
        )
    )
    assert bad_url_state["terminated_reason"] == "invalid_url"
    assert bad_url_state["final_response"] == {"detail": ERR_PRIVATE_NETWORK}
    assert bad_url_state["tool_status"] == {}

    unknown_op_state = asyncio.run(
        run_cookielens_workflow(
            "delete_history",
            website_url="https://example.com",
            registry=registry,
            validator=validator,
        )
    )
    assert unknown_op_state["terminated_reason"] == "unsupported_operation"
    assert "Unsupported operation" in unknown_op_state["final_response"]["detail"]


def test_policy_analyze_bounded_retry_terminates(validator: UrlValidator) -> None:
    attempts = 0

    def failing_groq(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    registry = _make_registry(
        validator,
        body_text="We collect cookies and personal information.",
        groq_handler=failing_groq,
    )
    final_state = asyncio.run(
        run_cookielens_workflow(
            "policy_analyze",
            policy_url="https://example.com/privacy",
            registry=registry,
            validator=validator,
            max_retries=2,
        )
    )
    # Initial attempt (1) + 2 bounded retries = 3 total attempts, then terminates cleanly.
    assert attempts == 3
    assert final_state["terminated_reason"] == "completed"
    assert final_state["final_response"]["analysis"] == MSG_POLICY_TEMP_UNAVAILABLE
    assert final_state["retry_count"] == 3


def test_graph_mermaid_diagram_renders(validator: UrlValidator) -> None:
    diagram = get_graph_mermaid(registry=_make_registry(validator), validator=validator)
    assert "validate_request" in diagram
    assert "detect_cookies" in diagram
    assert "discover_policy" in diagram
    assert "extract_policy" in diagram
    assert "finalize_error" in diagram
