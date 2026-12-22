"""Reusable typed LangGraph tools for deterministic cookie classification & party lookup."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.services.cookie_classifier import CookieCategory, classify_cookie
from backend.services.cookie_party import CookieParty, identify_cookie_party
from backend.services.privacy_risk import PrivacyRiskService, RiskLevel
from backend.services.recommendation import RecommendationAction, RecommendationService


class CookieClassificationInput(BaseModel):
    """Input schema for deterministic cookie classification."""

    name: str = Field(..., description="Cookie name only (never pass cookie value).")


class CookieClassificationOutput(BaseModel):
    """Typed output for deterministic cookie classification."""

    name: str
    category: CookieCategory

    def to_payload(self) -> dict[str, str]:
        return {"name": self.name, "category": self.category}


class CookiePartyInput(BaseModel):
    """Input schema for first-party vs third-party cookie identification."""

    url: str = Field(..., description="Final navigated website URL.")
    domain: str = Field(..., description="Cookie domain attribute.")


class CookiePartyOutput(BaseModel):
    """Typed output for cookie party identification."""

    url: str
    domain: str
    party: CookieParty

    def to_payload(self) -> dict[str, str]:
        return {"url": self.url, "domain": self.domain, "party": self.party}


def run_cookie_classification_tool(name: str) -> CookieClassificationOutput:
    """Run deterministic cookie classification without invoking an LLM."""
    return CookieClassificationOutput(name=name, category=classify_cookie(name))


def run_cookie_party_tool(url: str, domain: str) -> CookiePartyOutput:
    """Run deterministic cookie party identification without invoking an LLM."""
    return CookiePartyOutput(url=url, domain=domain, party=identify_cookie_party(url, domain))


def build_cookie_classification_tool() -> Any:
    """Create a LangChain/LangGraph `StructuredTool` for `classify_cookie`."""
    from langchain_core.tools import StructuredTool

    def _invoke(name: str) -> dict[str, str]:
        return run_cookie_classification_tool(name).to_payload()

    return StructuredTool.from_function(
        func=_invoke,
        name="classify_cookie",
        description=(
            "Deterministically classifies a cookie name into Essential, Analytics, "
            "Advertising, Functional, or Unknown using exact CookieLens rules. "
            "Never pass cookie values."
        ),
        args_schema=CookieClassificationInput,
    )


def build_cookie_party_tool() -> Any:
    """Create a LangChain/LangGraph `StructuredTool` for `identify_cookie_party`."""
    from langchain_core.tools import StructuredTool

    def _invoke(url: str, domain: str) -> dict[str, str]:
        return run_cookie_party_tool(url, domain).to_payload()

    return StructuredTool.from_function(
        func=_invoke,
        name="identify_cookie_party",
        description=(
            "Deterministically identifies whether a cookie is First-party or Third-party "
            "by comparing the final website hostname against the cookie domain."
        ),
        args_schema=CookiePartyInput,
    )


class PrivacyRiskInput(BaseModel):
    """Input schema for deterministic cookie privacy risk scoring."""

    model_config = ConfigDict(populate_by_name=True)

    category: str = Field(..., description="Cookie category (Essential/Functional/Analytics/Advertising/Unknown).")
    party: str = Field(..., description="Cookie party (First-party or Third-party).")
    secure: bool = Field(..., description="Whether the cookie has the Secure attribute.")
    http_only: bool = Field(..., alias="httpOnly", description="Whether the cookie has the HttpOnly attribute.")
    same_site: str | None = Field(default=None, alias="sameSite", description="SameSite attribute string.")
    expires: float = Field(..., description="Cookie expiration epoch seconds (-1 for session cookies).")


class PrivacyRiskOutput(BaseModel):
    """Typed output preserving camelCase `riskScore` and `riskLevel` keys."""

    model_config = ConfigDict(populate_by_name=True)

    risk_score: int = Field(..., alias="riskScore")
    risk_level: RiskLevel = Field(..., alias="riskLevel")

    def to_payload(self) -> dict[str, Any]:
        return {"riskScore": self.risk_score, "riskLevel": self.risk_level}


def run_privacy_risk_tool(
    *,
    category: str,
    party: str,
    secure: bool,
    http_only: bool,
    same_site: str | None,
    expires: float,
    service: PrivacyRiskService | None = None,
) -> PrivacyRiskOutput:
    """Run deterministic privacy risk scoring without invoking an LLM."""
    active_service = service or PrivacyRiskService()
    assessment = active_service.assess(
        category=category,
        party=party,
        secure=secure,
        http_only=http_only,
        same_site=same_site,
        expires=expires,
    )
    return PrivacyRiskOutput(
        riskScore=assessment.risk_score,
        riskLevel=assessment.risk_level,
    )


def build_privacy_risk_tool(service: PrivacyRiskService | None = None) -> Any:
    """Create a LangChain/LangGraph `StructuredTool` for deterministic risk scoring."""
    from langchain_core.tools import StructuredTool

    active_service = service or PrivacyRiskService()

    def _invoke(
        category: str,
        party: str,
        secure: bool,
        http_only: bool,
        expires: float,
        same_site: str | None = None,
    ) -> dict[str, Any]:
        return run_privacy_risk_tool(
            category=category,
            party=party,
            secure=secure,
            http_only=http_only,
            same_site=same_site,
            expires=expires,
            service=active_service,
        ).to_payload()

    return StructuredTool.from_function(
        func=_invoke,
        name="calculate_privacy_risk",
        description=(
            "Deterministically calculates CookieLens privacy riskScore (0-100) and "
            "riskLevel (Low/Medium/High). Never allow the LLM to override these values."
        ),
        args_schema=PrivacyRiskInput,
    )


class RecommendationInput(BaseModel):
    """Input schema for deterministic advisory cookie recommendations."""

    model_config = ConfigDict(populate_by_name=True)

    category: str = Field(..., description="Cookie category (Essential/Functional/Analytics/Advertising/Unknown).")
    risk_score: int = Field(..., ge=0, le=100, alias="riskScore", description="Calculated privacy risk score (0-100).")


class RecommendationOutput(BaseModel):
    """Typed advisory output preserving camelCase `recommendation` and `recommendationReason`."""

    model_config = ConfigDict(populate_by_name=True)

    recommendation: RecommendationAction
    recommendation_reason: str = Field(..., alias="recommendationReason")

    def to_payload(self) -> dict[str, Any]:
        return {
            "recommendation": self.recommendation,
            "recommendationReason": self.recommendation_reason,
        }


def run_recommendation_tool(
    *,
    category: str,
    risk_score: int,
    service: RecommendationService | None = None,
) -> RecommendationOutput:
    """Run deterministic advisory recommendation without invoking an LLM."""
    active_service = service or RecommendationService()
    result = active_service.evaluate(category=category, risk_score=risk_score)
    return RecommendationOutput(
        recommendation=result.recommendation,
        recommendationReason=result.recommendation_reason,
    )


def build_recommendation_tool(service: RecommendationService | None = None) -> Any:
    """Create a LangChain/LangGraph `StructuredTool` for deterministic cookie recommendations."""
    from langchain_core.tools import StructuredTool

    active_service = service or RecommendationService()

    def _invoke(category: str, risk_score: int) -> dict[str, Any]:
        return run_recommendation_tool(
            category=category,
            risk_score=risk_score,
            service=active_service,
        ).to_payload()

    return StructuredTool.from_function(
        func=_invoke,
        name="recommend_cookie_action",
        description=(
            "Deterministically generates advisory Accept/Reject/Customize recommendation "
            "and reason from cookie category and calculated riskScore. Advisory only; "
            "never modifies browser cookies and never overridden by the LLM."
        ),
        args_schema=RecommendationInput,
    )
