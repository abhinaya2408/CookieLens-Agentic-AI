"""End-to-end LangGraph integration connecting all 6 CookieLens agents.

Connected components:
- `CookieLensSupervisor` (operation validation & initial delegation)
- `CookieDetectionAgent` (Observe -> Decide -> Act -> Evaluate Playwright scan)
- `CookieIntelligenceAgent` (deterministic classify/party + bounded Groq explanations)
- `PrivacyRiskRecommendationAgent` (deterministic score/level/recommendation/reason)
- `PrivacyPolicyAgent` (discovery, extraction, baseline & targeted RAG, grounded Groq summary)
- `VerificationAgent` helpers (deterministic invariant checks & corrective routing)

Guarantees:
- Every request creates an isolated `EndToEndState` dict (zero cross-request leakage).
- Enforces total execution deadline (`asyncio.wait_for`), bounded retries, and `recursion_limit`.
- Records sanitized `ExecutionTraceEntry` records only (no cookie values, secrets, or raw text).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.cookie_detection_agent import CookieDetectionAgent
from backend.agents.cookie_intelligence_agent import CookieIntelligenceAgent
from backend.agents.privacy_policy_agent import (
    PrivacyPolicyAgent,
    evaluate_topic_coverage,
    targeted_keywords_for_topics,
)
from backend.agents.privacy_risk_agent import PrivacyRiskRecommendationAgent
from backend.agents.registry import CookieLensToolRegistry, build_default_tool_registry
from backend.agents.state import VALID_OPERATIONS, sanitize_state_cookies
from backend.agents.supervisor import ALLOWED_DELEGATIONS, PRIMARY_TOOL_BY_OPERATION
from backend.agents.verification_agent import (
    ExecutionTraceEntry,
    verify_cookie_analysis_results,
    verify_policy_analysis_results,
)
from backend.services.policy_retrieval import build_policy_context, retrieve_additional_chunks
from backend.utils.browser_security import validate_agent_target_url
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.end_to_end")

OperationName = Literal["cookie_scan", "policy_discover", "policy_analyze"]


class AgenticExecutionResult(BaseModel):
    """Structured outcome returned by `AgenticOrchestrator.execute`."""

    model_config = ConfigDict(extra="forbid")

    operation: str
    final_response: Any = None
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    traces: list[dict[str, Any]] = Field(default_factory=list)
    terminated_reason: str = ""
    retry_count: int = 0
    additional_retrievals: int = 0


class EndToEndState(TypedDict, total=False):
    """Per-request isolated state shared across all 6 agents."""

    operation: str
    website_url: str
    policy_url: str
    final_url: str
    selected_action: str
    detected_cookies: list[dict[str, Any]]
    enriched_cookies: list[dict[str, Any]]
    scored_cookies: list[dict[str, Any]]
    policy_text: str
    policy_total_characters: int
    policy_evidence: list[str]
    policy_context: str
    policy_analysis: str
    missing_topics: list[str]
    step_count: int
    retry_count: int
    max_retries: int
    additional_retrievals: int
    max_additional_retrievals: int
    next_route: str
    errors: list[str]
    warnings: list[str]
    traces: list[dict[str, Any]]
    final_response: Any
    terminated_reason: str


def _append_trace(
    state: EndToEndState,
    *,
    node: str,
    tool: str,
    decision: str,
    status: str,
    issue_count: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    next_step = state.get("step_count", 0) + 1
    traces = list(state.get("traces", []))
    entry = ExecutionTraceEntry(
        step=next_step,
        node=node,
        tool=tool,
        decision=decision,
        status=status,
        retry_count=state.get("retry_count", 0),
        issue_count=issue_count,
    )
    traces.append(entry.model_dump())
    return next_step, traces


class AgenticOrchestrator:
    """Unified per-request LangGraph orchestrator for all CookieLens AI workflows."""

    def __init__(
        self,
        *,
        registry: CookieLensToolRegistry | None = None,
        validator: UrlValidator | None = None,
        max_retries: int = 1,
        max_additional_retrievals: int = 1,
        max_concurrency: int = 2,
        max_llm_requests: int = 25,
        deadline_seconds: float = 120.0,
        now_epoch: int | None = None,
        detection_agent: CookieDetectionAgent | None = None,
        intelligence_agent: CookieIntelligenceAgent | None = None,
        risk_agent: PrivacyRiskRecommendationAgent | None = None,
        policy_agent: PrivacyPolicyAgent | None = None,
    ) -> None:
        self._registry = registry or build_default_tool_registry()
        self._validator = validator or UrlValidator()
        self._max_retries = max(0, min(max_retries, 3))
        self._max_additional_retrievals = max(0, min(max_additional_retrievals, 2))
        self._deadline_seconds = max(0.05, min(deadline_seconds, 300.0))
        self._now_epoch = now_epoch

        self._detection_agent = detection_agent or CookieDetectionAgent(
            self._registry,
            validator=self._validator,
            max_retries=min(self._max_retries, 2),
            deadline_seconds=self._deadline_seconds,
        )
        self._intelligence_agent = intelligence_agent or CookieIntelligenceAgent(
            self._registry,
            max_concurrency=max_concurrency,
            max_llm_requests=max_llm_requests,
            max_retries=min(self._max_retries, 1),
        )
        self._risk_agent = risk_agent or PrivacyRiskRecommendationAgent(self._registry)
        self._policy_agent = policy_agent or PrivacyPolicyAgent(
            self._registry,
            validator=self._validator,
            max_retrieval_attempts=1,
            max_llm_requests=1,
        )

    def build_graph(self) -> Any:
        """Compile the full multi-agent CookieLens LangGraph."""
        graph = StateGraph(EndToEndState)

        async def supervisor_route(state: EndToEndState) -> dict[str, Any]:
            op = state.get("operation", "")
            if op not in VALID_OPERATIONS:
                step, traces = _append_trace(
                    state,
                    node="supervisor",
                    tool="allowlist_check",
                    decision="finalize_error",
                    status="rejected",
                    issue_count=1,
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "next_route": "finalize_error",
                    "errors": [f"Unsupported operation: {op!r}"],
                    "terminated_reason": "unsupported_operation",
                }

            target = (
                state.get("policy_url", "")
                if op == "policy_analyze"
                else state.get("website_url", "")
            )
            try:
                validated = validate_agent_target_url(target, self._validator)
            except UrlValidationError as exc:
                step, traces = _append_trace(
                    state,
                    node="supervisor",
                    tool="url_validation",
                    decision="finalize_error",
                    status="rejected",
                    issue_count=1,
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "next_route": "finalize_error",
                    "errors": [str(exc)],
                    "terminated_reason": "invalid_url",
                }

            action = ALLOWED_DELEGATIONS[op]
            step, traces = _append_trace(
                state,
                node="supervisor",
                tool=PRIMARY_TOOL_BY_OPERATION[op],
                decision=action,
                status="delegated",
            )
            updates: dict[str, Any] = {
                "step_count": step,
                "traces": traces,
                "selected_action": action,
                "next_route": action,
            }
            if op == "policy_analyze":
                updates["policy_url"] = validated
            else:
                updates["website_url"] = validated
            return updates

        # ----------------------------
        # Cookie Analysis Multi-Agent Path
        # ----------------------------

        async def detect_cookies_step(state: EndToEndState) -> dict[str, Any]:
            det_state = await self._detection_agent.run(state["website_url"])
            status = det_state.get("completed_status", "failed")
            warnings = list(state.get("warnings", [])) + list(det_state.get("limitations", []))

            if status == "failed":
                err = det_state.get("last_error") or "Unable to scan the website"
                step, traces = _append_trace(
                    state,
                    node="cookie_detection_agent",
                    tool="detect_website_cookies",
                    decision="finalize_error",
                    status="failed",
                    issue_count=1,
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "warnings": warnings,
                    "errors": [err],
                    "next_route": "finalize_error",
                    "terminated_reason": det_state.get("error_kind") or "cookie_detection_failed",
                }

            cookies = sanitize_state_cookies(det_state.get("cookies", []))
            if not cookies:
                step, traces = _append_trace(
                    state,
                    node="cookie_detection_agent",
                    tool="detect_website_cookies",
                    decision="build_cookie_response",
                    status=status,
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "final_url": det_state.get("final_url", state["website_url"]),
                    "detected_cookies": [],
                    "scored_cookies": [],
                    "warnings": warnings,
                    "next_route": "build_cookie_response",
                }

            step, traces = _append_trace(
                state,
                node="cookie_detection_agent",
                tool="detect_website_cookies",
                decision="intelligence_agent",
                status="succeeded",
            )
            return {
                "step_count": step,
                "traces": traces,
                "final_url": det_state.get("final_url", state["website_url"]),
                "detected_cookies": cookies,
                "warnings": warnings,
                "next_route": "intelligence_agent",
            }

        async def intelligence_step(state: EndToEndState) -> dict[str, Any]:
            base_cookies = state.get("detected_cookies", [])
            target_url = state.get("final_url") or state["website_url"]
            intel_state = await self._intelligence_agent.run(target_url, base_cookies)
            intel_by_idx = intel_state.get("results", [])

            merged: list[dict[str, Any]] = []
            for base, intel in zip(base_cookies, intel_by_idx, strict=True):
                item = dict(base)
                item["category"] = intel["category"]
                item["party"] = intel["party"]
                item["aiExplanation"] = intel["aiExplanation"]
                merged.append(item)

            warnings = list(state.get("warnings", [])) + list(intel_state.get("warnings", []))
            step, traces = _append_trace(
                state,
                node="cookie_intelligence_agent",
                tool="classify+party+explain",
                decision="risk_recommendation_agent",
                status=intel_state.get("status", "completed"),
            )
            return {
                "step_count": step,
                "traces": traces,
                "enriched_cookies": merged,
                "warnings": warnings,
                "next_route": "risk_recommendation_agent",
            }

        async def risk_step(state: EndToEndState) -> dict[str, Any]:
            risk_state = await self._risk_agent.run(state.get("enriched_cookies", []))
            route_target = risk_state.get("route_target", "verification_failed")
            retries = state.get("retry_count", 0)
            max_retries = state.get("max_retries", self._max_retries)

            if route_target == "cookie_detection" and retries < max_retries:
                step, traces = _append_trace(
                    state,
                    node="privacy_risk_agent",
                    tool="risk+recommendation",
                    decision="detect_cookies_agent",
                    status="missing_inputs",
                    issue_count=len(risk_state.get("missing_fields", [])),
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "retry_count": retries + 1,
                    "next_route": "detect_cookies_agent",
                }
            if route_target in {"cookie_classification", "cookie_party"} and retries < max_retries:
                step, traces = _append_trace(
                    state,
                    node="privacy_risk_agent",
                    tool="risk+recommendation",
                    decision="intelligence_agent",
                    status="missing_inputs",
                    issue_count=len(risk_state.get("missing_fields", [])),
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "retry_count": retries + 1,
                    "next_route": "intelligence_agent",
                }
            if route_target != "completed":
                errs = risk_state.get("errors", ["Risk and recommendation failed."])
                step, traces = _append_trace(
                    state,
                    node="privacy_risk_agent",
                    tool="risk+recommendation",
                    decision="finalize_error",
                    status="failed",
                    issue_count=len(errs),
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "errors": errs,
                    "next_route": "finalize_error",
                    "terminated_reason": "risk_analysis_failed",
                }

            step, traces = _append_trace(
                state,
                node="privacy_risk_agent",
                tool="calculate_privacy_risk+recommend_cookie_action",
                decision="verify_cookies",
                status="succeeded",
            )
            return {
                "step_count": step,
                "traces": traces,
                "scored_cookies": risk_state.get("results", []),
                "next_route": "verify_cookies",
            }

        async def verify_cookies_step(state: EndToEndState) -> dict[str, Any]:
            report = verify_cookie_analysis_results(
                state.get("scored_cookies", []),
                now_epoch=self._now_epoch,
            )
            retries = state.get("retry_count", 0)
            max_retries = state.get("max_retries", self._max_retries)
            warnings = list(state.get("warnings", [])) + list(report.warnings)

            if report.passed:
                next_route = "build_cookie_response"
                retry_inc = 0
                status = "passed"
            elif report.route == "terminate_error":
                next_route = "finalize_error"
                retry_inc = 0
                status = "failed"
            elif retries < max_retries:
                mapping = {
                    "rescan_cookies": "detect_cookies_agent",
                    "recompute_deterministic": "risk_recommendation_agent",
                    "retry_explanations": "intelligence_agent",
                }
                next_route = mapping.get(report.route, "finalize_error")
                retry_inc = 1
                status = "corrective_retry"
            elif report.route == "retry_explanations":
                next_route = "build_cookie_response"
                retry_inc = 0
                status = "degraded_pass"
                warnings.append("Returning cookie scan with fallback AI explanation(s).")
            else:
                next_route = "finalize_error"
                retry_inc = 0
                status = "failed"

            issues = report.fatal_issues + report.recoverable_issues
            step, traces = _append_trace(
                state,
                node="verification_agent",
                tool="verify_cookie_analysis",
                decision=next_route,
                status=status,
                issue_count=len(issues),
            )
            updates: dict[str, Any] = {
                "step_count": step,
                "traces": traces,
                "warnings": warnings,
                "retry_count": retries + retry_inc,
                "next_route": next_route,
            }
            if next_route == "finalize_error":
                updates["errors"] = issues or ["Cookie verification failed."]
                updates["terminated_reason"] = "verification_failed"
            return updates

        async def build_cookie_response(state: EndToEndState) -> dict[str, Any]:
            items = state.get("scored_cookies", [])
            keys = (
                "name",
                "domain",
                "path",
                "expires",
                "secure",
                "httpOnly",
                "sameSite",
                "category",
                "party",
                "aiExplanation",
                "riskScore",
                "riskLevel",
                "recommendation",
                "recommendationReason",
            )
            formatted = [{k: item[k] for k in keys} for item in items]
            step, traces = _append_trace(
                state,
                node="response_builder",
                tool="cookie_schema",
                decision="END",
                status="completed",
            )
            return {
                "step_count": step,
                "traces": traces,
                "final_response": formatted,
                "terminated_reason": "completed",
            }

        # ----------------------------
        # Privacy Policy Multi-Agent Path
        # ----------------------------

        async def policy_discover_step(state: EndToEndState) -> dict[str, Any]:
            pol_state = await self._policy_agent.run(
                "policy_discover",
                website_url=state["website_url"],
            )
            if pol_state.get("errors"):
                step, traces = _append_trace(
                    state,
                    node="privacy_policy_agent",
                    tool="discover_privacy_policy",
                    decision="finalize_error",
                    status="failed",
                    issue_count=len(pol_state["errors"]),
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "errors": pol_state["errors"],
                    "next_route": "finalize_error",
                    "terminated_reason": pol_state.get("terminated_reason", "policy_discovery_failed"),
                }

            step, traces = _append_trace(
                state,
                node="privacy_policy_agent",
                tool="discover_privacy_policy",
                decision="END",
                status="completed",
            )
            return {
                "step_count": step,
                "traces": traces,
                "policy_url": pol_state["policy_url"],
                "final_response": {"policyUrl": pol_state["policy_url"]},
                "terminated_reason": "completed",
            }

        async def policy_analyze_step(state: EndToEndState) -> dict[str, Any]:
            pol_state = await self._policy_agent.run(
                "policy_analyze",
                policy_url=state["policy_url"],
            )
            if pol_state.get("errors"):
                step, traces = _append_trace(
                    state,
                    node="privacy_policy_agent",
                    tool="extract+retrieve+analyze",
                    decision="finalize_error",
                    status="failed",
                    issue_count=len(pol_state["errors"]),
                )
                return {
                    "step_count": step,
                    "traces": traces,
                    "errors": pol_state["errors"],
                    "next_route": "finalize_error",
                    "terminated_reason": pol_state.get("terminated_reason", "policy_analysis_failed"),
                }

            step, traces = _append_trace(
                state,
                node="privacy_policy_agent",
                tool="extract+retrieve+analyze",
                decision="verify_policy",
                status="succeeded",
            )
            return {
                "step_count": step,
                "traces": traces,
                "policy_text": pol_state.get("policy_text", ""),
                "policy_total_characters": pol_state.get("total_characters", 0),
                "policy_evidence": pol_state.get("evidence", []),
                "policy_context": pol_state.get("context", ""),
                "policy_analysis": pol_state.get("analysis", ""),
                "missing_topics": pol_state.get("missing_topics", []),
                "warnings": list(state.get("warnings", [])) + list(pol_state.get("warnings", [])),
                "next_route": "verify_policy",
            }

        async def policy_additional_retrieve_step(state: EndToEndState) -> dict[str, Any]:
            existing = list(state.get("policy_evidence", []))
            missing_before = list(state.get("missing_topics", []))
            extra_kw = targeted_keywords_for_topics(missing_before)
            additions = retrieve_additional_chunks(
                state.get("policy_text", ""),
                already_retrieved=existing,
                extra_keywords=extra_kw,
                max_additional=3,
            )
            merged = existing + additions
            _covered, missing_after = evaluate_topic_coverage(merged)
            warnings = list(state.get("warnings", []))
            if additions:
                warnings.append(f"Additional retrieval added {len(additions)} excerpt(s).")
            new_context = build_policy_context(merged)

            decision = "policy_reanalyze_step" if additions else "build_policy_response"
            step, traces = _append_trace(
                state,
                node="privacy_policy_agent",
                tool="retrieve_additional_chunks",
                decision=decision,
                status="succeeded" if additions else "no_new_excerpts",
            )
            return {
                "step_count": step,
                "traces": traces,
                "policy_evidence": merged,
                "policy_context": new_context,
                "missing_topics": missing_after,
                "warnings": warnings,
                "additional_retrievals": state.get("additional_retrievals", 0) + 1,
                "next_route": decision,
            }

        async def policy_reanalyze_step(state: EndToEndState) -> dict[str, Any]:
            summary = await self._registry.execute_tool(
                "policy_analyze",
                "analyze_policy_excerpts",
                {"context": state.get("policy_context", "")},
            )
            step, traces = _append_trace(
                state,
                node="privacy_policy_agent",
                tool="analyze_policy_excerpts",
                decision="verify_policy",
                status="succeeded",
            )
            return {
                "step_count": step,
                "traces": traces,
                "policy_analysis": str(summary),
                "next_route": "verify_policy",
            }

        async def verify_policy_step(state: EndToEndState) -> dict[str, Any]:
            evidence = state.get("policy_evidence", [])
            payload = {
                "policyUrl": state["policy_url"],
                "totalCharacters": state.get("policy_total_characters", 0),
                "retrievedChunks": len(evidence),
                "analysis": state.get("policy_analysis", ""),
                "evidence": evidence,
            }
            can_more = state.get("additional_retrievals", 0) < state.get(
                "max_additional_retrievals", self._max_additional_retrievals
            )
            report = verify_policy_analysis_results(
                payload,
                validator=self._validator,
                can_retrieve_more=can_more,
            )
            retries = state.get("retry_count", 0)
            max_retries = state.get("max_retries", self._max_retries)
            warnings = list(state.get("warnings", [])) + list(report.warnings)

            if report.passed:
                next_route = "build_policy_response"
                retry_inc = 0
                status = "passed"
            elif report.route == "terminate_error":
                next_route = "finalize_error"
                retry_inc = 0
                status = "failed"
            elif report.route == "retrieve_additional" and can_more:
                next_route = "policy_additional_retrieve_step"
                retry_inc = 0
                status = "needs_more_evidence"
            elif report.route == "retry_analysis" and retries < max_retries:
                next_route = "policy_reanalyze_step"
                retry_inc = 1
                status = "corrective_retry"
            else:
                next_route = "build_policy_response"
                retry_inc = 0
                status = "degraded_pass"
                warnings.append("Returning policy analysis with verification warnings.")

            issues = report.fatal_issues + report.recoverable_issues
            step, traces = _append_trace(
                state,
                node="verification_agent",
                tool="verify_policy_analysis",
                decision=next_route,
                status=status,
                issue_count=len(issues),
            )
            updates: dict[str, Any] = {
                "step_count": step,
                "traces": traces,
                "warnings": warnings,
                "retry_count": retries + retry_inc,
                "missing_topics": report.missing_topics or state.get("missing_topics", []),
                "next_route": next_route,
            }
            if next_route == "finalize_error":
                updates["errors"] = issues or ["Policy verification failed."]
                updates["terminated_reason"] = "verification_failed"
            return updates

        async def build_policy_response(state: EndToEndState) -> dict[str, Any]:
            evidence = state.get("policy_evidence", [])
            step, traces = _append_trace(
                state,
                node="response_builder",
                tool="policy_schema",
                decision="END",
                status="completed",
            )
            return {
                "step_count": step,
                "traces": traces,
                "final_response": {
                    "policyUrl": state["policy_url"],
                    "totalCharacters": state.get("policy_total_characters", 0),
                    "retrievedChunks": len(evidence),
                    "analysis": state.get("policy_analysis", ""),
                    "evidence": evidence,
                },
                "terminated_reason": "completed",
            }

        async def finalize_error(state: EndToEndState) -> dict[str, Any]:
            errors = state.get("errors", [])
            detail = errors[-1] if errors else "Workflow failed."
            step, traces = _append_trace(
                state,
                node="error_gate",
                tool="finalize_error",
                decision="END",
                status="failed",
                issue_count=len(errors),
            )
            return {
                "step_count": step,
                "traces": traces,
                "final_response": {"detail": detail},
                "terminated_reason": state.get("terminated_reason") or "error",
            }

        def pick_route(state: EndToEndState) -> str:
            return state.get("next_route", "finalize_error")

        graph.add_node("supervisor_route", supervisor_route)
        graph.add_node("detect_cookies_agent", detect_cookies_step)
        graph.add_node("intelligence_agent", intelligence_step)
        graph.add_node("risk_recommendation_agent", risk_step)
        graph.add_node("verify_cookies", verify_cookies_step)
        graph.add_node("build_cookie_response", build_cookie_response)
        graph.add_node("policy_discover_agent", policy_discover_step)
        graph.add_node("policy_analyze_agent", policy_analyze_step)
        graph.add_node("policy_additional_retrieve_step", policy_additional_retrieve_step)
        graph.add_node("policy_reanalyze_step", policy_reanalyze_step)
        graph.add_node("verify_policy", verify_policy_step)
        graph.add_node("build_policy_response", build_policy_response)
        graph.add_node("finalize_error", finalize_error)

        graph.add_edge(START, "supervisor_route")
        graph.add_conditional_edges(
            "supervisor_route",
            pick_route,
            {
                "delegate_cookie_scan": "detect_cookies_agent",
                "delegate_policy_discover": "policy_discover_agent",
                "delegate_policy_analyze": "policy_analyze_agent",
                "finalize_error": "finalize_error",
            },
        )

        # Cookie scan edges
        graph.add_conditional_edges(
            "detect_cookies_agent",
            pick_route,
            {
                "intelligence_agent": "intelligence_agent",
                "build_cookie_response": "build_cookie_response",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_edge("intelligence_agent", "risk_recommendation_agent")
        graph.add_conditional_edges(
            "risk_recommendation_agent",
            pick_route,
            {
                "verify_cookies": "verify_cookies",
                "detect_cookies_agent": "detect_cookies_agent",
                "intelligence_agent": "intelligence_agent",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_conditional_edges(
            "verify_cookies",
            pick_route,
            {
                "build_cookie_response": "build_cookie_response",
                "detect_cookies_agent": "detect_cookies_agent",
                "intelligence_agent": "intelligence_agent",
                "risk_recommendation_agent": "risk_recommendation_agent",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_edge("build_cookie_response", END)

        # Policy discovery & analysis edges
        graph.add_conditional_edges(
            "policy_discover_agent",
            lambda s: "finalize_error" if s.get("errors") else "end",
            {"finalize_error": "finalize_error", "end": END},
        )
        graph.add_conditional_edges(
            "policy_analyze_agent",
            pick_route,
            {
                "verify_policy": "verify_policy",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_conditional_edges(
            "verify_policy",
            pick_route,
            {
                "build_policy_response": "build_policy_response",
                "policy_additional_retrieve_step": "policy_additional_retrieve_step",
                "policy_reanalyze_step": "policy_reanalyze_step",
                "finalize_error": "finalize_error",
            },
        )
        graph.add_conditional_edges(
            "policy_additional_retrieve_step",
            pick_route,
            {
                "policy_reanalyze_step": "policy_reanalyze_step",
                "build_policy_response": "build_policy_response",
            },
        )
        graph.add_edge("policy_reanalyze_step", "verify_policy")
        graph.add_edge("build_policy_response", END)
        graph.add_edge("finalize_error", END)

        return graph.compile()

    async def execute(
        self,
        operation: str,
        *,
        website_url: str = "",
        policy_url: str = "",
        recursion_limit: int = 24,
    ) -> AgenticExecutionResult:
        """Run an isolated per-request workflow with total execution deadline."""
        compiled = self.build_graph()
        initial: EndToEndState = {
            "operation": operation,
            "website_url": website_url,
            "policy_url": policy_url,
            "final_url": "",
            "selected_action": "",
            "detected_cookies": [],
            "enriched_cookies": [],
            "scored_cookies": [],
            "policy_text": "",
            "policy_total_characters": 0,
            "policy_evidence": [],
            "policy_context": "",
            "policy_analysis": "",
            "missing_topics": [],
            "step_count": 0,
            "retry_count": 0,
            "max_retries": self._max_retries,
            "additional_retrievals": 0,
            "max_additional_retrievals": self._max_additional_retrievals,
            "next_route": "",
            "errors": [],
            "warnings": [],
            "traces": [],
            "final_response": None,
            "terminated_reason": "",
        }
        try:
            final_state = await asyncio.wait_for(
                compiled.ainvoke(initial, config={"recursion_limit": recursion_limit}),
                timeout=self._deadline_seconds,
            )
        except TimeoutError:
            logger.warning("Agentic workflow exceeded deadline (operation=%s)", operation)
            return AgenticExecutionResult(
                operation=operation,
                final_response={"detail": "Analysis request timed out."},
                errors=["Analysis request timed out."],
                traces=[
                    ExecutionTraceEntry(
                        step=1,
                        node="orchestrator",
                        tool="deadline_guard",
                        decision="END",
                        status="timeout",
                        retry_count=0,
                        issue_count=1,
                    ).model_dump()
                ],
                terminated_reason="deadline_exceeded",
            )
        except Exception as exc:
            err_type = type(exc).__name__
            is_recursion = err_type == "GraphRecursionError"
            logger.error(
                "Agentic workflow failed (operation=%s, error_type=%s)",
                operation,
                err_type,
            )
            detail = (
                "Analysis exceeded maximum workflow steps."
                if is_recursion
                else "Unable to complete analysis due to an internal workflow error."
            )
            return AgenticExecutionResult(
                operation=operation,
                final_response={"detail": detail},
                errors=[detail],
                traces=[
                    ExecutionTraceEntry(
                        step=1,
                        node="orchestrator",
                        tool="error_guard",
                        decision="END",
                        status="failed",
                        retry_count=0,
                        issue_count=1,
                    ).model_dump()
                ],
                terminated_reason="recursion_limit_exceeded" if is_recursion else "workflow_error",
            )

        return AgenticExecutionResult(
            operation=operation,
            final_response=final_state.get("final_response"),
            errors=list(final_state.get("errors", [])),
            warnings=list(final_state.get("warnings", [])),
            traces=list(final_state.get("traces", [])),
            terminated_reason=final_state.get("terminated_reason", ""),
            retry_count=final_state.get("retry_count", 0),
            additional_retrievals=final_state.get("additional_retrievals", 0),
        )

    def get_mermaid_diagram(self) -> str:
        """Return Mermaid representation of the actual implemented end-to-end graph."""
        return self.build_graph().get_graph().draw_mermaid()
