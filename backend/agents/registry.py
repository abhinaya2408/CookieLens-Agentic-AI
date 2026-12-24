"""Central typed tool registry enforcing strict per-workflow tool permissions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.services.cookie_detector import CookieDetector
from backend.services.groq_client import GroqService
from backend.services.policy_discovery import PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionService
from backend.services.policy_retrieval import PolicyRetrievalService
from backend.services.privacy_risk import PrivacyRiskService
from backend.services.recommendation import RecommendationService
from backend.tools.cookie_analysis_tools import (
    build_cookie_classification_tool,
    build_cookie_party_tool,
    build_privacy_risk_tool,
    build_recommendation_tool,
)
from backend.tools.cookie_detection_tool import build_cookie_detection_tool
from backend.tools.policy_tools import (
    build_policy_discovery_tool,
    build_policy_extraction_tool,
    build_policy_retrieval_tool,
)

# Strict least-privilege allowlist per workflow.
# History CRUD operations are intentionally excluded from agent tool permissions.
WORKFLOW_TOOL_PERMISSIONS: dict[str, frozenset[str]] = {
    "cookie_scan": frozenset(
        {
            "detect_website_cookies",
            "classify_cookie",
            "identify_cookie_party",
            "calculate_privacy_risk",
            "recommend_cookie_action",
            "explain_cookie_metadata",
        }
    ),
    "policy_discover": frozenset(
        {
            "discover_privacy_policy",
        }
    ),
    "policy_analyze": frozenset(
        {
            "extract_privacy_policy_text",
            "retrieve_policy_excerpts",
            "analyze_policy_excerpts",
        }
    ),
}


class ToolPermissionError(PermissionError):
    """Raised when a workflow tries to execute a tool outside its allowlist."""


class CookieExplanationInput(BaseModel):
    """Input schema for AI cookie explanation (metadata only — never cookie value)."""

    name: str = Field(..., description="Cookie name.")
    domain: str = Field(..., description="Cookie domain.")
    category: str = Field(..., description="Deterministic cookie category.")
    party: str = Field(..., description="First-party or Third-party.")


class PolicySummaryInput(BaseModel):
    """Input schema for AI summarization of retrieved policy excerpts."""

    context: str = Field(..., description="Numbered retrieved privacy policy excerpts.")


def build_cookie_explanation_tool(groq_service: GroqService | None = None) -> Any:
    """Create a typed `StructuredTool` wrapping `GroqService.aexplain_cookie`."""
    from langchain_core.tools import StructuredTool

    service = groq_service or GroqService()

    async def _invoke(name: str, domain: str, category: str, party: str) -> str:
        return await service.aexplain_cookie(
            name=name,
            domain=domain,
            category=category,
            party=party,
        )

    return StructuredTool.from_function(
        coroutine=_invoke,
        name="explain_cookie_metadata",
        description=(
            "Generates a plain-English <= 60-word explanation of cookie metadata "
            "(name, domain, category, party). Never pass cookie values."
        ),
        args_schema=CookieExplanationInput,
    )


def build_policy_analysis_tool(groq_service: GroqService | None = None) -> Any:
    """Create a typed `StructuredTool` wrapping `GroqService.aanalyze_policy`."""
    from langchain_core.tools import StructuredTool

    service = groq_service or GroqService()

    async def _invoke(context: str) -> str:
        return await service.aanalyze_policy(context)

    return StructuredTool.from_function(
        coroutine=_invoke,
        name="analyze_policy_excerpts",
        description=(
            "Summarizes numbered untrusted privacy policy excerpts into the 7 CookieLens "
            "privacy sections grounded solely in the supplied evidence."
        ),
        args_schema=PolicySummaryInput,
    )


class CookieLensToolRegistry:
    """Holds all typed CookieLens tools and enforces per-workflow execution permissions."""

    def __init__(self, tools: dict[str, Any] | None = None) -> None:
        self._tools: dict[str, Any] = dict(tools or {})

    def register(self, tool: Any) -> None:
        """Register a LangChain/LangGraph `StructuredTool` by its unique name."""
        self._tools[tool.name] = tool

    def list_tools(self) -> list[str]:
        """Return sorted list of registered tool names."""
        return sorted(self._tools.keys())

    def get_tool(self, tool_name: str) -> Any:
        if tool_name not in self._tools:
            raise KeyError(f"Tool not registered: {tool_name}")
        return self._tools[tool_name]

    def allowed_tools_for(self, operation: str) -> frozenset[str]:
        """Return the strict set of permitted tools for `operation`."""
        return WORKFLOW_TOOL_PERMISSIONS.get(operation, frozenset())

    def is_allowed(self, operation: str, tool_name: str) -> bool:
        return tool_name in self.allowed_tools_for(operation)

    async def execute_tool(
        self,
        operation: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> Any:
        """Validate workflow permission, validate input schema, and execute `tool_name`."""
        if not self.is_allowed(operation, tool_name):
            raise ToolPermissionError(
                f"Operation {operation!r} is not permitted to invoke tool {tool_name!r}."
            )
        tool = self.get_tool(tool_name)
        return await tool.ainvoke(arguments)


def build_default_tool_registry(
    *,
    cookie_detector: CookieDetector | None = None,
    privacy_risk_service: PrivacyRiskService | None = None,
    recommendation_service: RecommendationService | None = None,
    policy_discovery_service: PolicyDiscoveryService | None = None,
    policy_extraction_service: PolicyExtractionService | None = None,
    policy_retrieval_service: PolicyRetrievalService | None = None,
    groq_service: GroqService | None = None,
) -> CookieLensToolRegistry:
    """Register all existing CookieLens Python functions as typed LangGraph tools."""
    registry = CookieLensToolRegistry()
    registry.register(build_cookie_detection_tool(detector=cookie_detector))
    registry.register(build_cookie_classification_tool())
    registry.register(build_cookie_party_tool())
    registry.register(build_privacy_risk_tool(service=privacy_risk_service))
    registry.register(build_recommendation_tool(service=recommendation_service))
    registry.register(build_cookie_explanation_tool(groq_service=groq_service))
    registry.register(build_policy_discovery_tool(service=policy_discovery_service))
    registry.register(build_policy_extraction_tool(service=policy_extraction_service))
    registry.register(build_policy_retrieval_tool(service=policy_retrieval_service))
    registry.register(build_policy_analysis_tool(groq_service=groq_service))
    return registry
