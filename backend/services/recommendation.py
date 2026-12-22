"""Deterministic cookie recommendation engine matching `RecommendationService.java` verbatim.

Rule precedence (evaluated in exact original order):
1. `category == "Essential"`:
   - recommendation: `"Accept"`
   - reason if `riskScore >= 60`: `"Likely required, but review security concerns."`
   - reason if `riskScore < 60`: `"Likely required for basic website functionality."`
2. Non-Essential and `riskScore >= 60`:
   - recommendation: `"Reject"`
   - reason: `"This cookie has a high potential privacy risk."`
3. `category == "Functional"`:
   - recommendation: `"Customize"`
   - reason: `"Accept only if you need personalization."`
4. `category == "Analytics"`:
   - recommendation: `"Reject"`
   - reason: `"May collect browsing and usage information."`
5. `category == "Advertising"`:
   - recommendation: `"Reject"`
   - reason: `"May support advertising and user tracking."`
6. Default (`Unknown` or unlisted category):
   - recommendation: `"Customize"`
   - reason: `"Cookie purpose is uncertain. Review before accepting."`

Recommendations are strictly advisory and never accept, reject, modify, or delete cookies.
Never allow an LLM to override these deterministic decisions.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.services.privacy_risk import MEDIUM_RISK_UPPER_BOUND

RecommendationAction = Literal["Accept", "Reject", "Customize"]

HIGH_RISK_THRESHOLD = MEDIUM_RISK_UPPER_BOUND  # 60

REASON_ESSENTIAL_HIGH_RISK = "Likely required, but review security concerns."
REASON_ESSENTIAL = "Likely required for basic website functionality."
REASON_HIGH_RISK = "This cookie has a high potential privacy risk."
REASON_FUNCTIONAL = "Accept only if you need personalization."
REASON_ANALYTICS = "May collect browsing and usage information."
REASON_ADVERTISING = "May support advertising and user tracking."
REASON_UNKNOWN = "Cookie purpose is uncertain. Review before accepting."


class RecommendationResult(BaseModel):
    """Structured advisory recommendation preserving camelCase API keys."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    recommendation: RecommendationAction
    recommendation_reason: str = Field(..., alias="recommendationReason")

    def to_api_dict(self) -> dict[str, Any]:
        """Return exact CookieDetails keys: `recommendation` and `recommendationReason`."""
        return {
            "recommendation": self.recommendation,
            "recommendationReason": self.recommendation_reason,
        }


def recommend_cookie(category: str | None, risk_score: int) -> RecommendationAction:
    """Return `"Accept"`, `"Reject"`, or `"Customize"` matching `RecommendationService.java`."""
    if category == "Essential":
        return "Accept"

    if risk_score >= HIGH_RISK_THRESHOLD:
        return "Reject"

    if category == "Functional":
        return "Customize"

    if category == "Analytics":
        return "Reject"

    if category == "Advertising":
        return "Reject"

    return "Customize"


def get_recommendation_reason(category: str | None, risk_score: int) -> str:
    """Return the exact advisory explanation string matching `RecommendationService.java`."""
    if category == "Essential":
        if risk_score >= HIGH_RISK_THRESHOLD:
            return REASON_ESSENTIAL_HIGH_RISK
        return REASON_ESSENTIAL

    if risk_score >= HIGH_RISK_THRESHOLD:
        return REASON_HIGH_RISK

    if category == "Functional":
        return REASON_FUNCTIONAL

    if category == "Analytics":
        return REASON_ANALYTICS

    if category == "Advertising":
        return REASON_ADVERTISING

    return REASON_UNKNOWN


class RecommendationService:
    """Service wrapper preserving `RecommendationService.recommend` and `getReason`."""

    def recommend(self, category: str | None, risk_score: int) -> RecommendationAction:
        """Return deterministic advisory action for `(category, risk_score)`."""
        return recommend_cookie(category, risk_score)

    def get_reason(self, category: str | None, risk_score: int) -> str:
        """Return exact recommendation reason string for `(category, risk_score)`."""
        return get_recommendation_reason(category, risk_score)

    def evaluate(self, category: str | None, risk_score: int) -> RecommendationResult:
        """Return both `recommendation` and `recommendationReason` in a typed object."""
        return RecommendationResult(
            recommendation=self.recommend(category, risk_score),
            recommendationReason=self.get_reason(category, risk_score),
        )
