"""Reusable typed LangGraph tool for automatic privacy policy discovery."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.services.policy_discovery import PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionService


class PolicyDiscoveryInput(BaseModel):
    """Input schema for automatic privacy policy URL discovery."""

    url: str = Field(..., description="Public HTTP or HTTPS website URL to inspect.")


class PolicyDiscoveryOutput(BaseModel):
    """Typed output preserving `policyUrl` for downstream API and agent nodes."""

    model_config = ConfigDict(populate_by_name=True)

    requested_url: str
    final_url: str
    policy_url: str = Field(..., alias="policyUrl")
    score: int
    candidates_evaluated: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "policyUrl": self.policy_url,
            "requestedUrl": self.requested_url,
            "finalUrl": self.final_url,
            "score": self.score,
            "candidatesEvaluated": self.candidates_evaluated,
        }


async def run_policy_discovery_tool(
    url: str,
    *,
    service: PolicyDiscoveryService | None = None,
) -> PolicyDiscoveryOutput:
    """Run privacy policy link discovery with full URL and browser security checks."""
    active_service = service or PolicyDiscoveryService()
    result = await active_service.discover_policy_details(url)
    return PolicyDiscoveryOutput(
        requested_url=result.requested_url,
        final_url=result.final_url,
        policyUrl=result.policy_url,
        score=result.score,
        candidates_evaluated=result.candidates_evaluated,
    )


def build_policy_discovery_tool(service: PolicyDiscoveryService | None = None) -> Any:
    """Create a LangChain/LangGraph `StructuredTool` wrapping privacy policy discovery."""
    from langchain_core.tools import StructuredTool

    active_service = service or PolicyDiscoveryService()

    async def _invoke(url: str) -> dict[str, Any]:
        output = await run_policy_discovery_tool(url, service=active_service)
        return output.to_payload()

    return StructuredTool.from_function(
        coroutine=_invoke,
        name="discover_privacy_policy",
        description=(
            "Safely visits a public HTTP or HTTPS website in an isolated headless Chromium "
            "context, scores hyperlinks using CookieLens privacy rules, and returns the "
            "highest-scoring valid public privacy policy URL."
        ),
        args_schema=PolicyDiscoveryInput,
    )


class PolicyExtractionInput(BaseModel):
    """Input schema for visible privacy policy text extraction."""

    url: str = Field(..., description="Public HTTP or HTTPS privacy policy URL.")


class PolicyExtractionOutput(BaseModel):
    """Typed output marking extracted policy content strictly as untrusted data."""

    model_config = ConfigDict(populate_by_name=True)

    requested_url: str
    final_url: str
    text: str
    total_characters: int = Field(..., alias="totalCharacters")
    truncated: bool = False
    untrusted_data: bool = True

    def to_payload(self) -> dict[str, Any]:
        return {
            "requestedUrl": self.requested_url,
            "finalUrl": self.final_url,
            "text": self.text,
            "totalCharacters": self.total_characters,
            "truncated": self.truncated,
            "untrustedData": self.untrusted_data,
        }


async def run_policy_extraction_tool(
    url: str,
    *,
    service: PolicyExtractionService | None = None,
) -> PolicyExtractionOutput:
    """Run privacy policy text extraction with full URL and browser security checks."""
    active_service = service or PolicyExtractionService()
    result = await active_service.extract_policy_details(url)
    return PolicyExtractionOutput(
        requested_url=result.requested_url,
        final_url=result.final_url,
        text=result.text,
        totalCharacters=result.total_characters,
        truncated=result.truncated,
        untrusted_data=result.untrusted_data,
    )


def build_policy_extraction_tool(service: PolicyExtractionService | None = None) -> Any:
    """Create a LangChain/LangGraph `StructuredTool` wrapping privacy policy extraction."""
    from langchain_core.tools import StructuredTool

    active_service = service or PolicyExtractionService()

    async def _invoke(url: str) -> dict[str, Any]:
        output = await run_policy_extraction_tool(url, service=active_service)
        return output.to_payload()

    return StructuredTool.from_function(
        coroutine=_invoke,
        name="extract_privacy_policy_text",
        description=(
            "Safely visits a public HTTP or HTTPS privacy policy page in an isolated "
            "headless Chromium context, waits for JS rendering, validates the final URL, "
            "and returns visible policy text (marked as untrusted data) with character count."
        ),
        args_schema=PolicyExtractionInput,
    )
