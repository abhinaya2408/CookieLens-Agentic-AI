"""Cookie Intelligence Agent built with LangGraph.

Integrates:
- `classify_cookie` (deterministic — exact original Java rules)
- `identify_cookie_party` (deterministic — exact original Java rules)
- `explain_cookie_metadata` (Groq plain-English explanation, metadata only)

Guarantees:
- Never sends cookie values or secrets to Groq.
- Preserves exact `category`, `party`, and `aiExplanation` fields.
- Communicates uncertainty for `Unknown` cookies rather than inventing purpose.
- Bounds concurrency (`max_concurrency`), retries (`max_retries`), and total
  Groq request budget (`max_llm_requests`) for free-tier quota protection.
- Uses existing fallback messages when Groq fails, is unconfigured, or hits quota.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agents.registry import CookieLensToolRegistry, ToolPermissionError
from backend.agents.state import sanitize_state_cookies
from backend.services.groq_client import (
    MSG_CONFIG_MISSING,
    MSG_COOKIE_TEMP_UNAVAILABLE,
    MSG_COOKIE_UNAVAILABLE,
)

logger = logging.getLogger("cookielens.cookie_intelligence_agent")

RETRYABLE_FALLBACKS: frozenset[str] = frozenset(
    {
        MSG_COOKIE_UNAVAILABLE,
        MSG_COOKIE_TEMP_UNAVAILABLE,
    }
)
NON_RETRYABLE_FALLBACKS: frozenset[str] = frozenset({MSG_CONFIG_MISSING})

UNCERTAINTY_MARKERS: tuple[str, ...] = (
    "uncertain",
    "unknown",
    "unclear",
    "likely",
    "may ",
    "might",
    "possibly",
    "cannot confirm",
    "not clear",
    "not known",
)
UNKNOWN_UNCERTAINTY_NOTE = "Its exact purpose is uncertain based on the available metadata."


def _is_incomplete_explanation(text: str | None) -> bool:
    if text is None or not str(text).strip():
        return True
    stripped = str(text).strip()
    return stripped in RETRYABLE_FALLBACKS


def _ensure_unknown_uncertainty(category: str, explanation: str) -> str:
    """Ensure `Unknown` cookies communicate uncertainty when the LLM returns a real summary."""
    if category != "Unknown":
        return explanation
    if explanation in RETRYABLE_FALLBACKS or explanation in NON_RETRYABLE_FALLBACKS:
        return explanation
    lower = explanation.lower()
    if any(marker in lower for marker in UNCERTAINTY_MARKERS):
        return explanation
    return f"{explanation.rstrip()} {UNKNOWN_UNCERTAINTY_NOTE}"


class CookieIntelligenceState(TypedDict, total=False):
    """Typed shared state for the Cookie Intelligence Agent."""

    website_url: str
    cookies: list[dict[str, Any]]
    classified: list[dict[str, Any]]
    explanations: list[str]
    incomplete_indices: list[int]
    llm_requests_used: int
    max_llm_requests: int
    retry_count: int
    max_retries: int
    warnings: list[str]
    results: list[dict[str, Any]]
    status: str


class CookieIntelligenceAgent:
    """LangGraph agent enriching cookie metadata with deterministic tags and safe AI text."""

    def __init__(
        self,
        registry: CookieLensToolRegistry,
        *,
        max_concurrency: int = 2,
        max_llm_requests: int = 25,
        max_retries: int = 1,
    ) -> None:
        self._registry = registry
        self._max_concurrency = max(1, min(max_concurrency, 8))
        self._max_llm_requests = max(0, max_llm_requests)
        self._max_retries = max(0, min(max_retries, 2))

    async def _explain_one(
        self,
        semaphore: asyncio.Semaphore,
        cookie: dict[str, Any],
        cls_info: dict[str, str],
    ) -> str:
        async with semaphore:
            try:
                raw = await self._registry.execute_tool(
                    "cookie_scan",
                    "explain_cookie_metadata",
                    {
                        "name": cookie["name"],
                        "domain": cookie["domain"],
                        "category": cls_info["category"],
                        "party": cls_info["party"],
                    },
                )
            except (ToolPermissionError, Exception) as exc:
                logger.warning("Cookie explanation tool error: %s", type(exc).__name__)
                return MSG_COOKIE_TEMP_UNAVAILABLE

        text = str(raw).strip() if raw is not None else ""
        return text if text else MSG_COOKIE_UNAVAILABLE

    def build_graph(self) -> Any:
        """Compile the Cookie Intelligence LangGraph."""
        graph = StateGraph(CookieIntelligenceState)

        async def classify_and_identify(state: CookieIntelligenceState) -> dict[str, Any]:
            safe_cookies = sanitize_state_cookies(state.get("cookies", []))
            website_url = state.get("website_url", "")
            classified: list[dict[str, str]] = []

            for cookie in safe_cookies:
                cls_out = await self._registry.execute_tool(
                    "cookie_scan",
                    "classify_cookie",
                    {"name": cookie["name"]},
                )
                party_out = await self._registry.execute_tool(
                    "cookie_scan",
                    "identify_cookie_party",
                    {"url": website_url, "domain": cookie["domain"]},
                )
                classified.append(
                    {
                        "category": cls_out["category"],
                        "party": party_out["party"],
                    }
                )

            return {
                "cookies": safe_cookies,
                "classified": classified,
            }

        async def explain_batch(state: CookieIntelligenceState) -> dict[str, Any]:
            cookies = state.get("cookies", [])
            classified = state.get("classified", [])
            used = state.get("llm_requests_used", 0)
            budget = state.get("max_llm_requests", self._max_llm_requests)
            warnings = list(state.get("warnings", []))

            if not cookies:
                return {"explanations": [], "llm_requests_used": used, "warnings": warnings}

            # Deduplicate identical (name, domain, category, party) tuples to avoid
            # redundant Groq API calls for duplicate cookies across different paths.
            groups: dict[tuple[str, str, str, str], list[int]] = {}
            for idx, (cookie, cls_info) in enumerate(zip(cookies, classified, strict=True)):
                key = (
                    cookie["name"],
                    cookie["domain"],
                    cls_info["category"],
                    cls_info["party"],
                )
                groups.setdefault(key, []).append(idx)

            semaphore = asyncio.Semaphore(self._max_concurrency)
            explanations: list[str] = [MSG_COOKIE_TEMP_UNAVAILABLE] * len(cookies)
            tasks: list[tuple[list[int], asyncio.Task[str]]] = []

            for indices in groups.values():
                if used >= budget:
                    warnings.append("Groq explanation request limit reached; using fallback.")
                    continue
                rep = indices[0]
                used += 1
                tasks.append(
                    (
                        indices,
                        asyncio.create_task(
                            self._explain_one(semaphore, cookies[rep], classified[rep])
                        ),
                    )
                )

            if tasks:
                gathered = await asyncio.gather(*(task for _idxs, task in tasks))
                for (indices, _task), text in zip(tasks, gathered, strict=True):
                    for idx in indices:
                        explanations[idx] = text

            return {
                "explanations": explanations,
                "llm_requests_used": used,
                "warnings": warnings,
            }

        async def evaluate_explanations(state: CookieIntelligenceState) -> dict[str, Any]:
            explanations = state.get("explanations", [])
            incomplete = [
                idx for idx, text in enumerate(explanations) if _is_incomplete_explanation(text)
            ]
            return {"incomplete_indices": incomplete}

        async def retry_incomplete(state: CookieIntelligenceState) -> dict[str, Any]:
            cookies = state.get("cookies", [])
            classified = state.get("classified", [])
            explanations = list(state.get("explanations", []))
            incomplete = state.get("incomplete_indices", [])
            used = state.get("llm_requests_used", 0)
            budget = state.get("max_llm_requests", self._max_llm_requests)
            warnings = list(state.get("warnings", []))

            groups: dict[tuple[str, str, str, str], list[int]] = {}
            for idx in incomplete:
                key = (
                    cookies[idx]["name"],
                    cookies[idx]["domain"],
                    classified[idx]["category"],
                    classified[idx]["party"],
                )
                groups.setdefault(key, []).append(idx)

            semaphore = asyncio.Semaphore(self._max_concurrency)
            tasks: list[tuple[list[int], asyncio.Task[str]]] = []

            for indices in groups.values():
                if used >= budget:
                    warnings.append("Groq retry skipped: request limit reached.")
                    break
                rep = indices[0]
                used += 1
                tasks.append(
                    (
                        indices,
                        asyncio.create_task(
                            self._explain_one(semaphore, cookies[rep], classified[rep])
                        ),
                    )
                )

            if tasks:
                gathered = await asyncio.gather(*(task for _idxs, task in tasks))
                for (indices, _task), text in zip(tasks, gathered, strict=True):
                    for idx in indices:
                        explanations[idx] = text

            return {
                "explanations": explanations,
                "llm_requests_used": used,
                "retry_count": state.get("retry_count", 0) + 1,
                "warnings": warnings,
            }

        async def finalize(state: CookieIntelligenceState) -> dict[str, Any]:
            cookies = state.get("cookies", [])
            classified = state.get("classified", [])
            explanations = state.get("explanations", [])
            results: list[dict[str, Any]] = []
            has_fallback = False

            for cookie, cls_info, raw_expl in zip(
                cookies, classified, explanations, strict=True
            ):
                category = cls_info["category"]
                final_expl = raw_expl if raw_expl else MSG_COOKIE_UNAVAILABLE
                final_expl = _ensure_unknown_uncertainty(category, final_expl)
                if final_expl in RETRYABLE_FALLBACKS or final_expl in NON_RETRYABLE_FALLBACKS:
                    has_fallback = True
                results.append(
                    {
                        "name": cookie["name"],
                        "domain": cookie["domain"],
                        "category": category,
                        "party": cls_info["party"],
                        "aiExplanation": final_expl,
                    }
                )

            return {
                "results": results,
                "status": "completed_with_fallbacks" if has_fallback else "completed",
            }

        def route_after_evaluate(state: CookieIntelligenceState) -> str:
            incomplete = state.get("incomplete_indices", [])
            retries_left = state.get("retry_count", 0) < state.get("max_retries", self._max_retries)
            budget_left = state.get("llm_requests_used", 0) < state.get(
                "max_llm_requests", self._max_llm_requests
            )
            if incomplete and retries_left and budget_left:
                return "retry_incomplete"
            return "finalize"

        graph.add_node("classify_and_identify", classify_and_identify)
        graph.add_node("explain_batch", explain_batch)
        graph.add_node("evaluate_explanations", evaluate_explanations)
        graph.add_node("retry_incomplete", retry_incomplete)
        graph.add_node("finalize", finalize)

        graph.add_edge(START, "classify_and_identify")
        graph.add_edge("classify_and_identify", "explain_batch")
        graph.add_edge("explain_batch", "evaluate_explanations")
        graph.add_conditional_edges(
            "evaluate_explanations",
            route_after_evaluate,
            {
                "retry_incomplete": "retry_incomplete",
                "finalize": "finalize",
            },
        )
        graph.add_edge("retry_incomplete", "evaluate_explanations")
        graph.add_edge("finalize", END)

        return graph.compile()

    async def run(
        self,
        website_url: str,
        cookies: list[dict[str, Any]],
        *,
        recursion_limit: int = 16,
    ) -> CookieIntelligenceState:
        """Execute the Cookie Intelligence Agent over detected cookie metadata."""
        compiled = self.build_graph()
        initial: CookieIntelligenceState = {
            "website_url": website_url,
            "cookies": sanitize_state_cookies(cookies),
            "classified": [],
            "explanations": [],
            "incomplete_indices": [],
            "llm_requests_used": 0,
            "max_llm_requests": self._max_llm_requests,
            "retry_count": 0,
            "max_retries": self._max_retries,
            "warnings": [],
            "results": [],
            "status": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
