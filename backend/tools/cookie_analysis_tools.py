"""Reusable typed LangGraph tools for deterministic cookie classification & party lookup."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.services.cookie_classifier import CookieCategory, classify_cookie
from backend.services.cookie_party import CookieParty, identify_cookie_party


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
