"""Specialized Privacy Policy Agent built with LangGraph and Groq.

Supports two isolated operations:
- `policy_discover`: finds and validates a website's probable privacy policy URL,
  returning the exact original `{"policyUrl": "..."}` response.
- `policy_analyze`: extracts visible policy text (treated as untrusted data),
  runs baseline 1000/150/6 keyword RAG retrieval, evaluates topic coverage across
  the 7 privacy areas, performs at most a bounded additional retrieval for missing
  topics via `retrieve_additional_chunks`, and generates a grounded Groq summary
  preserving the exact 5-key contract (`policyUrl`, `totalCharacters`,
  `retrievedChunks`, `analysis`, `evidence`).

Guarantees:
- Never fabricates privacy claims absent from retrieved excerpts.
- Bounds tool calls, retrieval attempts, and LLM requests.
- Protects Groq prompts against prompt injection inside extracted policy text.
"""

from __future__ import annotations

import logging
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agents.registry import CookieLensToolRegistry, ToolPermissionError
from backend.services.policy_discovery import PolicyDiscoveryError
from backend.services.policy_extraction import PolicyExtractionError
from backend.services.policy_retrieval import (
    ERR_NO_RELEVANT_INFO,
    build_policy_context,
    retrieve_additional_chunks,
)
from backend.utils.browser_security import validate_agent_target_url
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.privacy_policy_agent")

PolicyOperation = Literal["policy_discover", "policy_analyze"]

# Topic coverage markers used to detect sparse evidence before calling Groq.
TOPIC_EVIDENCE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "data_collection": ("collect", "personal data", "personal information"),
    "cookie_usage": ("cookie", "tracking", "pixel", "local storage", "beacon"),
    "advertising": ("advertising", "targeted", "marketing", "personalized"),
    "third_party_sharing": ("third party", "third-party", "share", "partner", "vendor", "disclose"),
    "data_retention": ("retention", "retain", "store", "months", "years", "how long"),
    "privacy_rights": ("delete", "consent", "gdpr", "ccpa", "opt-out", "rights", "erasure", "access"),
}


def evaluate_topic_coverage(evidence: list[str]) -> tuple[list[str], list[str]]:
    """Return `(covered_topics, missing_topics)` strictly based on retrieved evidence."""
    joined = "\n".join(evidence).lower()
    covered: list[str] = []
    missing: list[str] = []

    for topic, keywords in TOPIC_EVIDENCE_KEYWORDS.items():
        if any(kw in joined for kw in keywords):
            covered.append(topic)
        else:
            missing.append(topic)

    return covered, missing


def targeted_keywords_for_topics(missing_topics: list[str]) -> list[str]:
    """Build deduplicated targeted keywords for bounded secondary retrieval."""
    keywords: list[str] = []
    for topic in missing_topics:
        for kw in TOPIC_EVIDENCE_KEYWORDS.get(topic, ()):
            if kw not in keywords:
                keywords.append(kw)
    return keywords


class PrivacyPolicyAgentState(TypedDict, total=False):
    """Typed shared state for the Privacy Policy Agent."""

    operation: str
    website_url: str
    policy_url: str
    policy_text: str
    total_characters: int
    evidence: list[str]
    context: str
    covered_topics: list[str]
    missing_topics: list[str]
    analysis: str
    tool_calls_used: int
    max_tool_calls: int
    retrieval_attempts: int
    max_retrieval_attempts: int
    llm_requests_used: int
    max_llm_requests: int
    errors: list[str]
    warnings: list[str]
    final_response: Any
    terminated_reason: str


class PrivacyPolicyAgent:
    """LangGraph agent orchestrating policy discovery, RAG retrieval, and grounded analysis."""

    def __init__(
        self,
        registry: CookieLensToolRegistry,
        *,
        validator: UrlValidator | None = None,
        max_tool_calls: int = 6,
        max_retrieval_attempts: int = 2,
        max_llm_requests: int = 1,
        max_additional_chunks: int = 3,
    ) -> None:
        self._registry = registry
        self._validator = validator or UrlValidator()
        self._max_tool_calls = max(1, min(max_tool_calls, 10))
        self._max_retrieval_attempts = max(1, min(max_retrieval_attempts, 3))
        self._max_llm_requests = max(1, min(max_llm_requests, 2))
        self._max_additional_chunks = max(1, min(max_additional_chunks, 6))

    def build_graph(self) -> Any:
        """Compile the Privacy Policy Agent LangGraph."""
        graph = StateGraph(PrivacyPolicyAgentState)

        async def validate_op(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            op = state.get("operation", "")
            if op not in {"policy_discover", "policy_analyze"}:
                return {
                    "errors": [f"Unsupported policy operation: {op!r}"],
                    "terminated_reason": "unsupported_operation",
                }
            target = state.get("policy_url", "") if op == "policy_analyze" else state.get("website_url", "")
            try:
                validated = validate_agent_target_url(target, self._validator)
            except UrlValidationError as exc:
                return {
                    "errors": [str(exc)],
                    "terminated_reason": "invalid_url",
                }
            if op == "policy_analyze":
                return {"policy_url": validated}
            return {"website_url": validated}

        async def discover_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            used = state.get("tool_calls_used", 0)
            if used >= state.get("max_tool_calls", self._max_tool_calls):
                return {
                    "errors": ["Tool call limit reached."],
                    "terminated_reason": "tool_limit_reached",
                }
            try:
                payload = await self._registry.execute_tool(
                    "policy_discover",
                    "discover_privacy_policy",
                    {"url": state["website_url"]},
                )
            except (UrlValidationError, PolicyDiscoveryError, ToolPermissionError) as exc:
                return {
                    "tool_calls_used": used + 1,
                    "errors": [str(exc)],
                    "terminated_reason": "policy_discovery_failed",
                }
            return {
                "tool_calls_used": used + 1,
                "policy_url": payload["policyUrl"],
                "final_response": {"policyUrl": payload["policyUrl"]},
                "terminated_reason": "completed",
            }

        async def extract_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            used = state.get("tool_calls_used", 0)
            if used >= state.get("max_tool_calls", self._max_tool_calls):
                return {
                    "errors": ["Tool call limit reached."],
                    "terminated_reason": "tool_limit_reached",
                }
            try:
                payload = await self._registry.execute_tool(
                    "policy_analyze",
                    "extract_privacy_policy_text",
                    {"url": state["policy_url"]},
                )
            except (UrlValidationError, PolicyExtractionError, ToolPermissionError) as exc:
                return {
                    "tool_calls_used": used + 1,
                    "errors": [str(exc)],
                    "terminated_reason": "policy_extraction_failed",
                }
            return {
                "tool_calls_used": used + 1,
                "policy_text": payload["text"],
                "total_characters": payload["totalCharacters"],
            }

        async def retrieve_baseline_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            used = state.get("tool_calls_used", 0)
            attempts = state.get("retrieval_attempts", 0) + 1
            if used >= state.get("max_tool_calls", self._max_tool_calls):
                return {
                    "errors": ["Tool call limit reached."],
                    "terminated_reason": "tool_limit_reached",
                }
            payload = await self._registry.execute_tool(
                "policy_analyze",
                "retrieve_policy_excerpts",
                {"text": state.get("policy_text", "")},
            )
            evidence = list(payload.get("evidence", []))
            if not evidence:
                return {
                    "tool_calls_used": used + 1,
                    "retrieval_attempts": attempts,
                    "evidence": [],
                    "context": "",
                    "errors": [ERR_NO_RELEVANT_INFO],
                    "terminated_reason": "insufficient_evidence",
                }
            covered, missing = evaluate_topic_coverage(evidence)
            return {
                "tool_calls_used": used + 1,
                "retrieval_attempts": attempts,
                "evidence": evidence,
                "context": payload.get("context", build_policy_context(evidence)),
                "covered_topics": covered,
                "missing_topics": missing,
            }

        async def retrieve_additional_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            attempts = state.get("retrieval_attempts", 0) + 1
            existing = list(state.get("evidence", []))
            missing_before = list(state.get("missing_topics", []))
            extra_kw = targeted_keywords_for_topics(missing_before)
            additions = retrieve_additional_chunks(
                state.get("policy_text", ""),
                already_retrieved=existing,
                extra_keywords=extra_kw,
                max_additional=self._max_additional_chunks,
            )
            merged = existing + additions
            covered, missing_after = evaluate_topic_coverage(merged)
            warnings = list(state.get("warnings", []))
            if additions:
                warnings.append(
                    f"Performed bounded additional retrieval (+{len(additions)} excerpt(s))."
                )
            return {
                "retrieval_attempts": attempts,
                "evidence": merged,
                "context": build_policy_context(merged),
                "covered_topics": covered,
                "missing_topics": missing_after,
                "warnings": warnings,
            }

        async def analyze_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            used_tools = state.get("tool_calls_used", 0)
            used_llm = state.get("llm_requests_used", 0)
            if used_tools >= state.get("max_tool_calls", self._max_tool_calls) or used_llm >= state.get(
                "max_llm_requests", self._max_llm_requests
            ):
                return {
                    "errors": ["LLM or tool request budget exhausted."],
                    "terminated_reason": "budget_exhausted",
                }

            missing = state.get("missing_topics", [])
            warnings = list(state.get("warnings", []))
            if missing:
                warnings.append(
                    "Policy excerpts do not clearly cover: " + ", ".join(missing) + "."
                )

            analysis = await self._registry.execute_tool(
                "policy_analyze",
                "analyze_policy_excerpts",
                {"context": state.get("context", "")},
            )
            evidence = state.get("evidence", [])
            return {
                "tool_calls_used": used_tools + 1,
                "llm_requests_used": used_llm + 1,
                "analysis": str(analysis),
                "warnings": warnings,
                "final_response": {
                    "policyUrl": state["policy_url"],
                    "totalCharacters": state.get("total_characters", 0),
                    "retrievedChunks": len(evidence),
                    "analysis": str(analysis),
                    "evidence": evidence,
                },
                "terminated_reason": "completed",
            }

        async def finalize_error_node(state: PrivacyPolicyAgentState) -> dict[str, Any]:
            errors = state.get("errors", [])
            return {
                "final_response": {"detail": errors[-1] if errors else "Policy workflow failed."},
                "terminated_reason": state.get("terminated_reason") or "error",
            }

        def route_after_validate(state: PrivacyPolicyAgentState) -> str:
            if state.get("errors"):
                return "finalize_error"
            return "discover" if state["operation"] == "policy_discover" else "extract"

        def route_after_extract(state: PrivacyPolicyAgentState) -> str:
            return "finalize_error" if state.get("errors") else "retrieve_baseline"

        def route_after_baseline(state: PrivacyPolicyAgentState) -> str:
            if state.get("errors"):
                return "finalize_error"
            if (
                state.get("missing_topics")
                and state.get("retrieval_attempts", 0)
                < state.get("max_retrieval_attempts", self._max_retrieval_attempts)
            ):
                return "retrieve_additional"
            return "analyze"

        graph.add_node("validate_op", validate_op)
        graph.add_node("discover", discover_node)
        graph.add_node("extract", extract_node)
        graph.add_node("retrieve_baseline", retrieve_baseline_node)
        graph.add_node("retrieve_additional", retrieve_additional_node)
        graph.add_node("analyze", analyze_node)
        graph.add_node("finalize_error", finalize_error_node)

        graph.add_edge(START, "validate_op")
        graph.add_conditional_edges(
            "validate_op",
            route_after_validate,
            {
                "discover": "discover",
                "extract": "extract",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_edge("discover", END)
        graph.add_conditional_edges(
            "extract",
            route_after_extract,
            {
                "retrieve_baseline": "retrieve_baseline",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_conditional_edges(
            "retrieve_baseline",
            route_after_baseline,
            {
                "retrieve_additional": "retrieve_additional",
                "analyze": "analyze",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_edge("retrieve_additional", "analyze")
        graph.add_edge("analyze", END)
        graph.add_edge("finalize_error", END)

        return graph.compile()

    async def run(
        self,
        operation: str,
        *,
        website_url: str = "",
        policy_url: str = "",
        recursion_limit: int = 16,
    ) -> PrivacyPolicyAgentState:
        """Execute the Privacy Policy Agent with bounded tool, retrieval, and LLM limits."""
        compiled = self.build_graph()
        initial: PrivacyPolicyAgentState = {
            "operation": operation,
            "website_url": website_url,
            "policy_url": policy_url,
            "policy_text": "",
            "total_characters": 0,
            "evidence": [],
            "context": "",
            "covered_topics": [],
            "missing_topics": [],
            "analysis": "",
            "tool_calls_used": 0,
            "max_tool_calls": self._max_tool_calls,
            "retrieval_attempts": 0,
            "max_retrieval_attempts": self._max_retrieval_attempts,
            "llm_requests_used": 0,
            "max_llm_requests": self._max_llm_requests,
            "errors": [],
            "warnings": [],
            "final_response": None,
            "terminated_reason": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
