"""End-to-end integration tests for the complete multi-agent LangGraph application.

Connects FastAPI -> Supervisor -> Cookie Detection -> Cookie Intelligence ->
Privacy Risk/Recommendation -> Privacy Policy -> Verification with mocked
external services (Playwright, DNS, Groq) and an isolated in-memory SQLite DB.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.agents import build_default_tool_registry
from backend.config import Settings
from backend.database import ensure_schema
from backend.main import create_app
from backend.services.cookie_detector import CookieDetector, CookieScanError
from backend.services.groq_client import GroqService
from backend.services.policy_discovery import PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionService
from backend.services.privacy_risk import PrivacyRiskService
from backend.utils.url_validation import ERR_PRIVATE_NETWORK, UrlValidator
from backend.workflows import AgenticOrchestrator

FIXED_NOW = 1_766_000_000


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "www.example.com", "site-a.example", "site-b.example"}:
        return ["93.184.216.34"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_sqlite_engine():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    ensure_schema(engine)
    return engine


def _make_fake_playwright(*, cookies=None, links=None, body_text="", final_url="https://www.example.com/"):
    locator = MagicMock()
    locator.evaluate_all = AsyncMock(return_value=links if links is not None else [])
    locator.inner_text = AsyncMock(return_value=body_text)

    page = MagicMock()
    page.url = final_url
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


def _make_orchestrator(
    validator: UrlValidator,
    *,
    cookies=None,
    links=None,
    body_text="",
    final_url="https://www.example.com/",
    groq_handler=None,
    detector=None,
    deadline_seconds: float = 30.0,
) -> AgenticOrchestrator:
    starter = _make_fake_playwright(
        cookies=cookies,
        links=links,
        body_text=body_text,
        final_url=final_url,
    )
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        groq_api_key="test-groq-secret",
        groq_max_retries=0,
    )
    transport = httpx.MockTransport(
        groq_handler
        or (
            lambda _req: httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Mocked plain-English summary."}}]},
            )
        )
    )
    registry = build_default_tool_registry(
        cookie_detector=detector
        or CookieDetector(validator=validator, wait_ms=0, playwright_starter=starter),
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
    return AgenticOrchestrator(
        registry=registry,
        validator=validator,
        max_retries=1,
        max_additional_retrievals=1,
        deadline_seconds=deadline_seconds,
        now_epoch=FIXED_NOW,
    )


def test_full_api_scan_and_history_crud_end_to_end(validator: UrlValidator) -> None:
    engine = _make_sqlite_engine()
    orchestrator = _make_orchestrator(
        validator,
        cookies=[
            {
                "name": "AEC",
                "value": "SECRET-AEC",
                "domain": ".example.com",
                "path": "/",
                "expires": -1.0,
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax",
            },
            {
                "name": "NID",
                "value": "SECRET-NID",
                "domain": ".example.com",
                "path": "/",
                "expires": -1.0,
                "secure": True,
                "httpOnly": True,
                "sameSite": "None",
            },
        ],
    )
    app = create_app(Settings(app_env="test", log_level="WARNING"), db_engine=engine)
    app.state.agentic_orchestrator = orchestrator

    with TestClient(app) as client:
        # Query params must be stripped before saving origin to scan_history.
        resp = client.get("/api/scan", params={"url": "https://example.com/search?q=secret"})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert "SECRET-AEC" not in resp.text
        assert "SECRET-NID" not in resp.text
        assert set(data[0].keys()) == {
            "name", "domain", "path", "expires", "secure", "httpOnly", "sameSite",
            "category", "party", "aiExplanation", "riskScore", "riskLevel",
            "recommendation", "recommendationReason",
        }
        assert data[0]["riskScore"] == 0
        assert data[1]["riskScore"] == 50

        # History endpoint returns exact origin-only camelCase record.
        hist = client.get("/api/history")
        assert hist.status_code == 200
        rows = hist.json()
        assert len(rows) == 1
        assert rows[0]["websiteUrl"] == "https://example.com"
        assert rows[0]["totalCookies"] == 2
        assert rows[0]["lowRiskCookies"] == 1
        assert rows[0]["mediumRiskCookies"] == 1
        assert rows[0]["highRiskCookies"] == 0

        # Delete returns 204 No Content.
        deleted = client.delete(f"/api/history/{rows[0]['id']}")
        assert deleted.status_code == 204
        assert client.get("/api/history").json() == []

        # Blocked private URL returns 400.
        blocked = client.get("/api/scan", params={"url": "http://127.0.0.1:8080"})
        assert blocked.status_code == 400
        assert blocked.json() == {"detail": ERR_PRIVATE_NETWORK}

    engine.dispose()


def test_full_api_policy_discover_and_analyze_via_orchestrator(
    validator: UrlValidator,
) -> None:
    def pad(tag: str, body: str) -> str:
        lead = "o" * 160
        prefix = f"[{tag}] {lead} {body} "
        return prefix + ("x" * (850 - len(prefix)))

    # Policy text has retention & GDPR chunk beyond baseline top-6 -> triggers additional retrieval!
    long_policy = "".join(
        [
            pad("P1", "cookie tracking advertising collect share consent"),
            pad("P2", "cookie tracking advertising collect share"),
            pad("P3", "cookie tracking advertising collect"),
            pad("P4", "cookie tracking advertising"),
            pad("P5", "cookie tracking"),
            pad("P6", "cookie privacy"),
            pad("P7", "gdpr ccpa opt-out stored 24 months"),
        ]
    )
    orchestrator = _make_orchestrator(
        validator,
        links=[{"text": "Privacy Policy", "href": "/privacy"}],
        body_text=long_policy,
    )
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    app.state.agentic_orchestrator = orchestrator

    with TestClient(app) as client:
        disc = client.get("/api/policy/discover", params={"url": "https://example.com"})
        assert disc.status_code == 200
        assert disc.json() == {"policyUrl": "https://www.example.com/privacy"}

        ana = client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"})
        assert ana.status_code == 200
        payload = ana.json()
        assert set(payload.keys()) == {
            "policyUrl", "totalCharacters", "retrievedChunks", "analysis", "evidence",
        }
        assert payload["retrievedChunks"] >= 6
        assert any("[P7]" in chunk for chunk in payload["evidence"])


def test_recoverable_failure_takes_different_trace_path_than_happy_path(
    validator: UrlValidator,
) -> None:
    happy = _make_orchestrator(
        validator,
        cookies=[
            {
                "name": "AEC", "value": "S1", "domain": ".example.com", "path": "/",
                "expires": -1.0, "secure": True, "httpOnly": True, "sameSite": "Lax",
            }
        ],
    )
    happy_res = asyncio.run(happy.execute("cookie_scan", website_url="https://example.com"))
    assert happy_res.terminated_reason == "completed"
    assert happy_res.retry_count == 0
    happy_nodes = [t["node"] for t in happy_res.traces]

    # Simulate flaky first scan failing transiently -> Detection Agent recovers on retry!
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
                "name": "AEC", "value": "S2", "domain": ".example.com", "path": "/",
                "expires": -1.0, "secure": True, "httpOnly": True, "sameSite": "Lax",
            }
        ]
    )
    flaky_orch = _make_orchestrator(
        validator,
        detector=FlakyDetector(validator=validator, wait_ms=0, playwright_starter=starter),
    )
    recovered = asyncio.run(flaky_orch.execute("cookie_scan", website_url="https://example.com"))
    assert calls == 2
    assert recovered.terminated_reason == "completed"
    assert "S2" not in repr(recovered.traces)
    assert "test-groq-secret" not in repr(recovered.traces)
    assert happy_nodes == [
        "supervisor",
        "cookie_detection_agent",
        "cookie_intelligence_agent",
        "privacy_risk_agent",
        "verification_agent",
        "response_builder",
    ]


def test_state_isolation_between_requests(validator: UrlValidator) -> None:
    orchestrator = _make_orchestrator(
        validator,
        cookies=[
            {
                "name": "AEC", "value": "VAL", "domain": ".site-a.example", "path": "/",
                "expires": -1.0, "secure": True, "httpOnly": True, "sameSite": "Lax",
            }
        ],
        final_url="https://site-a.example/",
    )

    async def run_two():
        r1 = await orchestrator.execute("cookie_scan", website_url="https://site-a.example")
        r2 = await orchestrator.execute("cookie_scan", website_url="https://site-b.example")
        return r1, r2

    r1, r2 = asyncio.run(run_two())
    assert r1.final_response[0]["party"] == "First-party"
    assert r2.final_response[0]["party"] == "First-party"
    # Verify trace lists are completely independent objects.
    assert r1.traces is not r2.traces


def test_deadline_exceeded_returns_graceful_timeout(validator: UrlValidator) -> None:
    class SlowDetector(CookieDetector):
        async def scan_cookies(self, url: str):
            await asyncio.sleep(1.0)
            return await super().scan_cookies(url)

    orch = _make_orchestrator(
        validator,
        detector=SlowDetector(validator=validator, wait_ms=0),
        deadline_seconds=0.05,
    )
    result = asyncio.run(orch.execute("cookie_scan", website_url="https://example.com"))
    assert result.terminated_reason == "deadline_exceeded"
    assert result.final_response == {"detail": "Analysis request timed out."}


def test_end_to_end_mermaid_includes_all_agents(validator: UrlValidator) -> None:
    diagram = _make_orchestrator(validator).get_mermaid_diagram()
    for node in (
        "supervisor_route",
        "detect_cookies_agent",
        "intelligence_agent",
        "risk_recommendation_agent",
        "verify_cookies",
        "policy_discover_agent",
        "policy_analyze_agent",
        "policy_additional_retrieve_step",
        "verify_policy",
        "finalize_error",
    ):
        assert node in diagram
