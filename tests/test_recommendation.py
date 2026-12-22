"""Deterministic parity tests for the Cookie Recommendation Engine.

Verifies exact rule precedence, actions, and reason strings against
`com.cookielens.service.RecommendationService`.
"""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from backend.services.recommendation import (
    REASON_ADVERTISING,
    REASON_ANALYTICS,
    REASON_ESSENTIAL,
    REASON_ESSENTIAL_HIGH_RISK,
    REASON_FUNCTIONAL,
    REASON_HIGH_RISK,
    REASON_UNKNOWN,
    RecommendationResult,
    RecommendationService,
    get_recommendation_reason,
    recommend_cookie,
)
from backend.tools.cookie_analysis_tools import (
    build_recommendation_tool,
    run_recommendation_tool,
)


def _java_reference_recommendation(category: str, risk_score: int) -> tuple[str, str]:
    """Direct line-by-line mirror of `RecommendationService.java`."""
    if category == "Essential":
        reason = (
            "Likely required, but review security concerns."
            if risk_score >= 60
            else "Likely required for basic website functionality."
        )
        return "Accept", reason

    if risk_score >= 60:
        return "Reject", "This cookie has a high potential privacy risk."

    if category == "Functional":
        return "Customize", "Accept only if you need personalization."

    if category == "Analytics":
        return "Reject", "May collect browsing and usage information."

    if category == "Advertising":
        return "Reject", "May support advertising and user tracking."

    return "Customize", "Cookie purpose is uncertain. Review before accepting."


ALL_CATEGORIES = ["Essential", "Functional", "Analytics", "Advertising", "Unknown", "Other"]
BOUNDARY_SCORES = [0, 29, 30, 59, 60, 80, 99, 100]


@pytest.mark.parametrize(
    "category,score,expected_action,expected_reason",
    [
        # Essential stays Accept even at High risk, with security-warning reason.
        ("Essential", 0, "Accept", REASON_ESSENTIAL),
        ("Essential", 59, "Accept", REASON_ESSENTIAL),
        ("Essential", 60, "Accept", REASON_ESSENTIAL_HIGH_RISK),
        ("Essential", 100, "Accept", REASON_ESSENTIAL_HIGH_RISK),
        # Non-Essential High risk (>= 60) overrides category rule precedence.
        ("Functional", 59, "Customize", REASON_FUNCTIONAL),
        ("Functional", 60, "Reject", REASON_HIGH_RISK),
        ("Analytics", 25, "Reject", REASON_ANALYTICS),
        ("Analytics", 59, "Reject", REASON_ANALYTICS),
        ("Analytics", 60, "Reject", REASON_HIGH_RISK),
        ("Advertising", 40, "Reject", REASON_ADVERTISING),
        ("Advertising", 59, "Reject", REASON_ADVERTISING),
        ("Advertising", 60, "Reject", REASON_HIGH_RISK),
        ("Unknown", 20, "Customize", REASON_UNKNOWN),
        ("Unknown", 59, "Customize", REASON_UNKNOWN),
        ("Unknown", 60, "Reject", REASON_HIGH_RISK),
        ("Unlisted", 10, "Customize", REASON_UNKNOWN),
        ("Unlisted", 75, "Reject", REASON_HIGH_RISK),
    ],
)
def test_recommendation_rules_and_precedence(
    category: str,
    score: int,
    expected_action: str,
    expected_reason: str,
) -> None:
    service = RecommendationService()
    assert recommend_cookie(category, score) == expected_action
    assert get_recommendation_reason(category, score) == expected_reason
    result = service.evaluate(category, score)
    assert result.to_api_dict() == {
        "recommendation": expected_action,
        "recommendationReason": expected_reason,
    }


def test_exhaustive_matrix_matches_java_reference() -> None:
    for category, score in itertools.product(ALL_CATEGORIES, BOUNDARY_SCORES):
        expected_action, expected_reason = _java_reference_recommendation(category, score)
        assert recommend_cookie(category, score) == expected_action
        assert get_recommendation_reason(category, score) == expected_reason


def test_null_category_safe_fallback() -> None:
    # Documented null-safety improvement vs Java NullPointerException on null category.
    assert recommend_cookie(None, 20) == "Customize"
    assert get_recommendation_reason(None, 20) == REASON_UNKNOWN
    assert recommend_cookie(None, 60) == "Reject"
    assert get_recommendation_reason(None, 60) == REASON_HIGH_RISK


def test_recommendation_result_forbids_extras() -> None:
    with pytest.raises(ValidationError):
        RecommendationResult(
            recommendation="Accept",
            recommendationReason=REASON_ESSENTIAL,
            value="forbidden",
        )


def test_reusable_langgraph_recommendation_tool() -> None:
    output = run_recommendation_tool(category="Essential", risk_score=65)
    assert output.to_payload() == {
        "recommendation": "Accept",
        "recommendationReason": REASON_ESSENTIAL_HIGH_RISK,
    }

    tool = build_recommendation_tool()
    assert tool.name == "recommend_cookie_action"
    assert tool.invoke({"category": "Advertising", "riskScore": 50}) == {
        "recommendation": "Reject",
        "recommendationReason": REASON_ADVERTISING,
    }
    assert tool.invoke({"category": "Functional", "risk_score": 25}) == {
        "recommendation": "Customize",
        "recommendationReason": REASON_FUNCTIONAL,
    }
