"""Reusable typed LangGraph tool for automatic privacy policy discovery."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.services.policy_discovery import PolicyDiscoveryService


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
