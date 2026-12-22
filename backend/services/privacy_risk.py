"""Deterministic privacy risk scoring matching `PrivacyRiskService.java` verbatim.

All weights, conditions, thresholds, and capping are copied directly from
`com.cookielens.service.PrivacyRiskService`:
- Category: Essential=0, Functional=10, Analytics=25, Advertising=40, default/Unknown=20
- Third-party (`party == "Third-party"`): +25
- Insecure (`not secure`): +15
- Not HttpOnly (`not httpOnly`): +10
- Cross-site (`sameSite` equals `"NONE"`, case-insensitive): +10
- Long expiration (`(expires - current_epoch_second) / 86400 > 365`): +15
- Cap: `min(score, 100)`
- Risk levels: `< 30` -> `"Low"`, `< 60` -> `"Medium"`, `>= 60` -> `"High"`

These scores are deterministic heuristic estimates and must NEVER be overridden
by an LLM.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RiskLevel = Literal["Low", "Medium", "High"]

CATEGORY_RISK_SCORES: dict[str, int] = {
    "Essential": 0,
    "Functional": 10,
    "Analytics": 25,
    "Advertising": 40,
}
DEFAULT_CATEGORY_RISK_SCORE = 20

THIRD_PARTY_RISK_DELTA = 25
INSECURE_RISK_DELTA = 15
NOT_HTTP_ONLY_RISK_DELTA = 10
SAMESITE_NONE_RISK_DELTA = 10
LONG_EXPIRATION_RISK_DELTA = 15

LONG_EXPIRATION_DAYS_THRESHOLD = 365
SECONDS_PER_DAY = 86400
MAX_RISK_SCORE = 100

LOW_RISK_UPPER_BOUND = 30     # exclusive: 0..29 -> Low
MEDIUM_RISK_UPPER_BOUND = 60  # exclusive: 30..59 -> Medium, 60..100 -> High


class PrivacyRiskAssessment(BaseModel):
    """Structured risk assessment preserving original camelCase response keys."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    risk_score: int = Field(..., ge=0, le=MAX_RISK_SCORE, alias="riskScore")
    risk_level: RiskLevel = Field(..., alias="riskLevel")

    def to_api_dict(self) -> dict[str, Any]:
        """Return exact CookieDetails keys: `riskScore` and `riskLevel`."""
        return {
            "riskScore": self.risk_score,
            "riskLevel": self.risk_level,
        }


def calculate_risk(
    category: str | None,
    party: str | None,
    secure: bool,
    http_only: bool,
    same_site: str | None,
    expires: float | None,
    *,
    now_epoch: int | None = None,
) -> int:
    """Calculate deterministic risk score (0..100) matching `PrivacyRiskService.java`."""
    score = CATEGORY_RISK_SCORES.get(category or "", DEFAULT_CATEGORY_RISK_SCORE)

    if party == "Third-party":
        score += THIRD_PARTY_RISK_DELTA

    if not secure:
        score += INSECURE_RISK_DELTA

    if not http_only:
        score += NOT_HTTP_ONLY_RISK_DELTA

    if same_site is not None and same_site.lower() == "none":
        score += SAMESITE_NONE_RISK_DELTA

    # Match Java `Instant.now().getEpochSecond()` integer epoch seconds.
    current_time = int(now_epoch) if now_epoch is not None else int(time.time())
    if expires is not None and math.isfinite(expires):
        remaining_days = (float(expires) - current_time) / SECONDS_PER_DAY
        if remaining_days > LONG_EXPIRATION_DAYS_THRESHOLD:
            score += LONG_EXPIRATION_RISK_DELTA

    return min(score, MAX_RISK_SCORE)


def get_risk_level(score: int) -> RiskLevel:
    """Map numeric risk score to `"Low"`, `"Medium"`, or `"High"`."""
    if score < LOW_RISK_UPPER_BOUND:
        return "Low"
    if score < MEDIUM_RISK_UPPER_BOUND:
        return "Medium"
    return "High"


class PrivacyRiskService:
    """Service wrapper preserving `PrivacyRiskService` with injectable clock for tests."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time

    def calculate_risk(
        self,
        category: str | None,
        party: str | None,
        secure: bool,
        http_only: bool,
        same_site: str | None,
        expires: float | None,
    ) -> int:
        """Compute risk score (0..100) using this service's clock."""
        return calculate_risk(
            category=category,
            party=party,
            secure=secure,
            http_only=http_only,
            same_site=same_site,
            expires=expires,
            now_epoch=int(self._clock()),
        )

    def get_risk_level(self, score: int) -> RiskLevel:
        """Map numeric score to `"Low"`, `"Medium"`, or `"High"`."""
        return get_risk_level(score)

    def assess(
        self,
        category: str | None,
        party: str | None,
        secure: bool,
        http_only: bool,
        same_site: str | None,
        expires: float | None,
    ) -> PrivacyRiskAssessment:
        """Return both `riskScore` and `riskLevel` in a typed Pydantic object."""
        score = self.calculate_risk(
            category=category,
            party=party,
            secure=secure,
            http_only=http_only,
            same_site=same_site,
            expires=expires,
        )
        return PrivacyRiskAssessment(
            riskScore=score,
            riskLevel=self.get_risk_level(score),
        )
