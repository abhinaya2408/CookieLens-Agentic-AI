"""Deterministic parity tests for privacy risk scoring matching `PrivacyRiskService.java`.

Uses a controlled fixed clock for all expiration-dependent checks so tests are
100% deterministic and directly comparable to Java `Instant.now().getEpochSecond()`.
"""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from backend.services.privacy_risk import (
    SECONDS_PER_DAY,
    PrivacyRiskAssessment,
    PrivacyRiskService,
    calculate_risk,
    get_risk_level,
)
from backend.tools.cookie_analysis_tools import (
    build_privacy_risk_tool,
    run_privacy_risk_tool,
)

FIXED_NOW = 1_766_000_000


def _java_reference_risk(
    category: str,
    party: str,
    secure: bool,
    http_only: bool,
    same_site: str | None,
    expires: float,
    now_epoch: int,
) -> tuple[int, str]:
    """Direct line-by-line mirror of `PrivacyRiskService.java` for parity checks."""
    score = 0
    if category == "Essential":
        pass
    elif category == "Functional":
        score += 10
    elif category == "Analytics":
        score += 25
    elif category == "Advertising":
        score += 40
    else:
        score += 20

    if party == "Third-party":
        score += 25
    if not secure:
        score += 15
    if not http_only:
        score += 10
    if same_site is not None and same_site.lower() == "none":
        score += 10

    remaining_days = (expires - now_epoch) / 86400
    if remaining_days > 365:
        score += 15

    capped = min(score, 100)
    level = "Low" if capped < 30 else ("Medium" if capped < 60 else "High")
    return capped, level


@pytest.fixture
def risk_service() -> PrivacyRiskService:
    return PrivacyRiskService(clock=lambda: float(FIXED_NOW) + 0.99)


@pytest.mark.parametrize(
    "category,expected_base",
    [
        ("Essential", 0),
        ("Functional", 10),
        ("Analytics", 25),
        ("Advertising", 40),
        ("Unknown", 20),
        ("OtherUnlisted", 20),
        (None, 20),
    ],
)
def test_category_base_risk_scores(
    risk_service: PrivacyRiskService,
    category: str | None,
    expected_base: int,
) -> None:
    score = risk_service.calculate_risk(
        category=category,
        party="First-party",
        secure=True,
        http_only=True,
        same_site="LAX",
        expires=-1.0,
    )
    assert score == expected_base


@pytest.mark.parametrize(
    "party,secure,http_only,same_site,expected",
    [
        ("First-party", True, True, "LAX", 0),
        ("First-party", True, True, "STRICT", 0),
        ("First-party", True, True, "null", 0),
        ("First-party", True, True, None, 0),
        ("First-party", True, True, "NONE", 10),
        ("First-party", True, True, "none", 10),
        ("First-party", True, True, "None", 10),
        ("First-party", True, False, "LAX", 10),
        ("First-party", False, True, "LAX", 15),
        ("Third-party", True, True, "LAX", 25),
        ("Third-party", False, False, "NONE", 60),
    ],
)
def test_individual_and_combined_security_flag_contributions(
    risk_service: PrivacyRiskService,
    party: str,
    secure: bool,
    http_only: bool,
    same_site: str | None,
    expected: int,
) -> None:
    score = risk_service.calculate_risk(
        category="Essential",
        party=party,
        secure=secure,
        http_only=http_only,
        same_site=same_site,
        expires=-1.0,
    )
    assert score == expected


@pytest.mark.parametrize(
    "expires,expected_delta",
    [
        (-1.0, 0),                                   # Session cookie
        (0.0, 0),                                    # Epoch zero
        (float(FIXED_NOW - 100), 0),                 # Past
        (float(FIXED_NOW), 0),                       # Now
        (float(FIXED_NOW + 365 * SECONDS_PER_DAY - 1), 0),   # Just under 365 days
        (float(FIXED_NOW + 365 * SECONDS_PER_DAY), 0),       # Exactly 365 days (strict >)
        (float(FIXED_NOW + 365 * SECONDS_PER_DAY + 0.5), 15),  # Fractional > 365 days
        (float(FIXED_NOW + 365 * SECONDS_PER_DAY + 1), 15),  # 365 days + 1 second
        (float(FIXED_NOW + 400 * SECONDS_PER_DAY), 15),      # 400 days
        (None, 0),                                   # Missing expiry treated safely
        (float("nan"), 0),                           # Non-finite expiry treated safely
        (float("inf"), 0),                           # Non-finite expiry treated safely
    ],
)
def test_expiration_boundaries_with_controlled_clock(
    risk_service: PrivacyRiskService,
    expires: float | None,
    expected_delta: int,
) -> None:
    score = risk_service.calculate_risk(
        category="Essential",
        party="First-party",
        secure=True,
        http_only=True,
        same_site="LAX",
        expires=expires,
    )
    assert score == expected_delta


@pytest.mark.parametrize(
    "score,expected_level",
    [
        (0, "Low"),
        (29, "Low"),
        (30, "Medium"),
        (59, "Medium"),
        (60, "High"),
        (99, "High"),
        (100, "High"),
    ],
)
def test_risk_level_boundaries(score: int, expected_level: str) -> None:
    assert get_risk_level(score) == expected_level


def test_score_capped_at_100(risk_service: PrivacyRiskService) -> None:
    # Raw sum: 40 (Advertising) + 25 (Third-party) + 15 (!secure) + 10 (!httpOnly)
    #          + 10 (SameSite=NONE) + 15 (>365d) = 115 -> capped at 100
    assessment = risk_service.assess(
        category="Advertising",
        party="Third-party",
        secure=False,
        http_only=False,
        same_site="NONE",
        expires=float(FIXED_NOW + 730 * SECONDS_PER_DAY),
    )
    assert assessment.risk_score == 100
    assert assessment.risk_level == "High"
    assert assessment.to_api_dict() == {"riskScore": 100, "riskLevel": "High"}


def test_readme_sample_calculation_matches_java(risk_service: PrivacyRiskService) -> None:
    # README sample: Third-party Advertising cookie, secure=false, no other factors -> 80 / High
    assessment = risk_service.assess(
        category="Advertising",
        party="Third-party",
        secure=False,
        http_only=True,
        same_site="LAX",
        expires=-1.0,
    )
    assert assessment.to_api_dict() == {"riskScore": 80, "riskLevel": "High"}


def test_exhaustive_parity_matrix_against_java_formula() -> None:
    categories = ["Essential", "Functional", "Analytics", "Advertising", "Unknown"]
    parties = ["First-party", "Third-party"]
    flags = [True, False]
    same_sites = ["STRICT", "LAX", "NONE", "null"]
    expiries = [
        -1.0,
        float(FIXED_NOW + 365 * SECONDS_PER_DAY),
        float(FIXED_NOW + 366 * SECONDS_PER_DAY),
    ]

    for category, party, secure, http_only, same_site, expires in itertools.product(
        categories, parties, flags, flags, same_sites, expiries
    ):
        expected_score, expected_level = _java_reference_risk(
            category, party, secure, http_only, same_site, expires, FIXED_NOW
        )
        actual_score = calculate_risk(
            category, party, secure, http_only, same_site, expires, now_epoch=FIXED_NOW
        )
        assert actual_score == expected_score
        assert get_risk_level(actual_score) == expected_level


def test_assessment_schema_enforces_bounds_and_forbids_extras() -> None:
    with pytest.raises(ValidationError):
        PrivacyRiskAssessment(riskScore=101, riskLevel="High")
    with pytest.raises(ValidationError):
        PrivacyRiskAssessment(riskScore=-1, riskLevel="Low")
    with pytest.raises(ValidationError):
        PrivacyRiskAssessment(riskScore=10, riskLevel="Low", value="forbidden")


def test_reusable_langgraph_privacy_risk_tool(risk_service: PrivacyRiskService) -> None:
    out = run_privacy_risk_tool(
        category="Analytics",
        party="First-party",
        secure=True,
        http_only=False,
        same_site="LAX",
        expires=float(FIXED_NOW + 400 * SECONDS_PER_DAY),
        service=risk_service,
    )
    # 25 (Analytics) + 10 (!httpOnly) + 15 (>365d) = 50 -> Medium
    assert out.to_payload() == {"riskScore": 50, "riskLevel": "Medium"}

    tool = build_privacy_risk_tool(service=risk_service)
    assert tool.name == "calculate_privacy_risk"
    payload = tool.invoke(
        {
            "category": "Advertising",
            "party": "First-party",
            "secure": True,
            "httpOnly": True,
            "sameSite": "NONE",
            "expires": -1.0,
        }
    )
    # 40 (Advertising) + 10 (SameSite=NONE) = 50 -> Medium
    assert payload == {"riskScore": 50, "riskLevel": "Medium"}
