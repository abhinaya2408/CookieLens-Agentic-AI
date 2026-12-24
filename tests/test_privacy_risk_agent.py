"""Automated tests for the Privacy Risk and Recommendation Agent.

Verifies exact deterministic Java parity across all category and risk-level
combinations, zero LLM calls, invariant verification, and routing back to
earlier tools when required inputs are missing (never fabricating values).
"""

from __future__ import annotations

import asyncio
import itertools

import httpx
import pytest

from backend.agents import (
    PrivacyRiskRecommendationAgent,
    build_default_tool_registry,
    inspect_required_fields,
    verify_risk_and_recommendation,
)
from backend.config import Settings
from backend.services.groq_client import GroqService
from backend.services.privacy_risk import SECONDS_PER_DAY, PrivacyRiskService
from backend.services.recommendation import (
    REASON_ADVERTISING,
    REASON_ANALYTICS,
    REASON_ESSENTIAL,
    REASON_ESSENTIAL_HIGH_RISK,
    REASON_FUNCTIONAL,
    REASON_HIGH_RISK,
    REASON_UNKNOWN,
)

FIXED_NOW = 1_766_000_000


def _make_agent(*, groq_spy=None) -> PrivacyRiskRecommendationAgent:
    settings = Settings(app_env="test", log_level="WARNING", groq_api_key="test-key")
    handler = groq_spy or (lambda _req: httpx.Response(500))
    registry = build_default_tool_registry(
        privacy_risk_service=PrivacyRiskService(clock=lambda: float(FIXED_NOW)),
        groq_service=GroqService(settings, async_transport=httpx.MockTransport(handler)),
    )
    return PrivacyRiskRecommendationAgent(registry)


def test_all_categories_and_risk_levels_match_java_with_zero_llm_calls() -> None:
    llm_calls = 0

    def spy(_req: httpx.Request) -> httpx.Response:
        nonlocal llm_calls
        llm_calls += 1
        return httpx.Response(500)

    agent = _make_agent(groq_spy=spy)
    categories = ["Essential", "Functional", "Analytics", "Advertising", "Unknown"]
    parties = ["First-party", "Third-party"]
    flags = [True, False]
    cookies = []
    for idx, (category, party, secure, http_only) in enumerate(
        itertools.product(categories, parties, flags, flags)
    ):
        cookies.append(
            {
                "name": f"c_{idx}",
                "domain": ".example.com",
                "path": "/",
                "expires": float(FIXED_NOW + 400 * SECONDS_PER_DAY) if idx % 2 else -1.0,
                "secure": secure,
                "httpOnly": http_only,
                "sameSite": "NONE" if idx % 3 == 0 else "LAX",
                "category": category,
                "party": party,
                "aiExplanation": "Kept intact.",
                "value": "MUST_BE_STRIPPED",
            }
        )

    state = asyncio.run(agent.run(cookies))

    assert llm_calls == 0
    assert state["status"] == "completed"
    assert state["route_target"] == "completed"
    assert state["verification_results"]["passed"] is True
    assert len(state["results"]) == len(cookies)

    for item in state["results"]:
        assert "value" not in item
        assert item["aiExplanation"] == "Kept intact."
        assert 0 <= item["riskScore"] <= 100
        ok, issues = verify_risk_and_recommendation(item)
        assert ok is True, issues


def test_preserves_exact_reasons_across_precedence_rules() -> None:
    agent = _make_agent()
    cookies = [
        # Essential Low -> Accept
        {
            "name": "AEC", "domain": ".example.com", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": True, "sameSite": "LAX",
            "category": "Essential", "party": "First-party",
        },
        # Essential High (25+15+10+10=60) -> Accept + security warning
        {
            "name": "sessionid", "domain": ".tracker.com", "path": "/", "expires": -1.0,
            "secure": False, "httpOnly": False, "sameSite": "NONE",
            "category": "Essential", "party": "Third-party",
        },
        # Functional Low (10) -> Customize
        {
            "name": "theme", "domain": ".example.com", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": True, "sameSite": "LAX",
            "category": "Functional", "party": "First-party",
        },
        # Analytics Medium (25+10=35) -> Reject
        {
            "name": "_ga", "domain": ".example.com", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": False, "sameSite": "LAX",
            "category": "Analytics", "party": "First-party",
        },
        # Advertising Medium (40) -> Reject
        {
            "name": "NID", "domain": ".example.com", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": True, "sameSite": "LAX",
            "category": "Advertising", "party": "First-party",
        },
        # Advertising High (40+25=65) -> Reject + high risk reason
        {
            "name": "IDE", "domain": ".doubleclick.net", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": True, "sameSite": "LAX",
            "category": "Advertising", "party": "Third-party",
        },
        # Unknown Low (20) -> Customize
        {
            "name": "misc", "domain": ".example.com", "path": "/", "expires": -1.0,
            "secure": True, "httpOnly": True, "sameSite": "LAX",
            "category": "Unknown", "party": "First-party",
        },
    ]

    state = asyncio.run(agent.run(cookies))
    expected = [
        (0, "Low", "Accept", REASON_ESSENTIAL),
        (60, "High", "Accept", REASON_ESSENTIAL_HIGH_RISK),
        (10, "Low", "Customize", REASON_FUNCTIONAL),
        (35, "Medium", "Reject", REASON_ANALYTICS),
        (40, "Medium", "Reject", REASON_ADVERTISING),
        (65, "High", "Reject", REASON_HIGH_RISK),
        (20, "Low", "Customize", REASON_UNKNOWN),
    ]
    for item, (score, level, rec, reason) in zip(state["results"], expected, strict=True):
        assert (item["riskScore"], item["riskLevel"], item["recommendation"], item["recommendationReason"]) == (
            score,
            level,
            rec,
            reason,
        )


@pytest.mark.parametrize(
    "cookie,expected_route",
    [
        ({"name": "AEC", "domain": ".example.com", "secure": True, "httpOnly": True}, "cookie_detection"),
        ({"name": "AEC", "domain": ".example.com", "secure": True, "httpOnly": True, "expires": -1.0, "party": "First-party"}, "cookie_classification"),
        ({"name": "AEC", "domain": ".example.com", "secure": True, "httpOnly": True, "expires": -1.0, "category": "Essential"}, "cookie_party"),
    ],
)
def test_incomplete_inputs_route_back_without_fabricating_values(
    cookie: dict,
    expected_route: str,
) -> None:
    agent = _make_agent()
    missing, route = inspect_required_fields([cookie])
    assert missing
    assert route == expected_route

    state = asyncio.run(agent.run([cookie]))
    assert state["status"] == "missing_inputs"
    assert state["route_target"] == expected_route
    assert state["results"] == []


def test_verify_detects_tampered_score_or_recommendation() -> None:
    tampered = {
        "category": "Advertising",
        "riskScore": 80,
        "riskLevel": "Low",  # tampered!
        "recommendation": "Accept",  # tampered!
        "recommendationReason": REASON_ESSENTIAL,  # tampered!
    }
    ok, issues = verify_risk_and_recommendation(tampered)
    assert ok is False
    assert len(issues) == 3

    out_of_bounds, oob_issues = verify_risk_and_recommendation(
        {
            "category": "Essential",
            "riskScore": 150,
            "riskLevel": "High",
            "recommendation": "Accept",
            "recommendationReason": REASON_ESSENTIAL_HIGH_RISK,
        }
    )
    assert out_of_bounds is False
    assert any("out of bounds" in i for i in oob_issues)
