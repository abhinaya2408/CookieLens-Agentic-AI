"""Result Verification and Agentic Corrective Workflow built with LangGraph.

Validates cookie-scan and privacy-policy outputs deterministically before returning
them to the user, routes recoverable failures to the appropriate corrective action,
performs bounded retries/additional retrieval, and records sanitized execution traces
(never storing private reasoning, credentials, cookie values, or raw policy text).
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict

from backend.agents.privacy_policy_agent import evaluate_topic_coverage
from backend.agents.state import FORBIDDEN_STATE_KEYS
from backend.services.cookie_classifier import COOKIE_CATEGORIES
from backend.services.cookie_party import FIRST_PARTY, THIRD_PARTY
from backend.services.groq_client import (
    MSG_COOKIE_TEMP_UNAVAILABLE,
    MSG_COOKIE_UNAVAILABLE,
    MSG_POLICY_TEMP_UNAVAILABLE,
    MSG_POLICY_UNAVAILABLE,
)
from backend.services.privacy_risk import calculate_risk, get_risk_level
from backend.services.recommendation import get_recommendation_reason, recommend_cookie
from backend.utils.url_validation import UrlValidationError, UrlValidator

CorrectiveRoute = Literal[
    "finalize",
    "rescan_cookies",
    "recompute_deterministic",
    "retry_explanations",
    "retrieve_additional",
    "retry_analysis",
    "terminate_error",
]

REQUIRED_COOKIE_FIELDS: tuple[str, ...] = (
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

VALID_PARTIES = frozenset({FIRST_PARTY, THIRD_PARTY})
VALID_RECOMMENDATIONS = frozenset({"Accept", "Reject", "Customize"})
MISSING_EXPLANATION_MARKERS = frozenset({MSG_COOKIE_UNAVAILABLE, MSG_COOKIE_TEMP_UNAVAILABLE})
MISSING_POLICY_MARKERS = frozenset({MSG_POLICY_UNAVAILABLE, MSG_POLICY_TEMP_UNAVAILABLE})

_EXCERPT_REF_RE = re.compile(r"\bexcerpt\s+(\d+)\b", re.IGNORECASE)
_DURATION_CLAIM_RE = re.compile(r"\b(\d+)\s+(day|days|month|months|year|years)\b", re.IGNORECASE)
_LAW_TERMS: tuple[str, ...] = ("gdpr", "ccpa", "hipaa", "cpra")


class ExecutionTraceEntry(BaseModel):
    """Sanitized internal trace entry (no private reasoning, secrets, or cookie values)."""

    model_config = ConfigDict(extra="forbid")

    step: int
    node: str
    tool: str
    decision: str
    status: str
    retry_count: int
    issue_count: int


class VerificationReport(BaseModel):
    """Structured deterministic verification report."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    route: CorrectiveRoute
    fatal_issues: list[str] = []
    recoverable_issues: list[str] = []
    warnings: list[str] = []
    missing_topics: list[str] = []


def verify_cookie_analysis_results(
    cookies: list[dict[str, Any]],
    *,
    now_epoch: int | None = None,
) -> VerificationReport:
    """Deterministically verify all cookie analysis invariants before returning to user."""
    fatal: list[str] = []
    recoverable: list[str] = []
    warnings: list[str] = []
    has_missing_fields = False
    has_deterministic_mismatch = False
    has_missing_explanation = False

    if not isinstance(cookies, list):
        return VerificationReport(
            passed=False,
            route="terminate_error",
            fatal_issues=["Cookie analysis result must be a list."],
        )

    for idx, item in enumerate(cookies):
        if not isinstance(item, dict):
            fatal.append(f"cookie[{idx}]: entry must be a dict")
            continue

        # Hard security invariant: no actual cookie values or secrets.
        leaked = [k for k in item if k in FORBIDDEN_STATE_KEYS]
        if leaked:
            fatal.append(f"cookie[{idx}]: forbidden key(s) present: {sorted(leaked)}")
            continue

        missing = [f for f in REQUIRED_COOKIE_FIELDS if f not in item or item[f] is None]
        if missing:
            recoverable.append(f"cookie[{idx}]: missing field(s) {missing}")
            has_missing_fields = True
            continue

        if item["category"] not in COOKIE_CATEGORIES:
            recoverable.append(f"cookie[{idx}]: invalid category {item['category']!r}")
            has_deterministic_mismatch = True

        if item["party"] not in VALID_PARTIES:
            recoverable.append(f"cookie[{idx}]: invalid party {item['party']!r}")
            has_deterministic_mismatch = True

        expected_score = calculate_risk(
            item["category"],
            item["party"],
            bool(item["secure"]),
            bool(item["httpOnly"]),
            item["sameSite"],
            float(item["expires"]),
            now_epoch=now_epoch,
        )
        if item["riskScore"] != expected_score:
            recoverable.append(
                f"cookie[{idx}]: riskScore mismatch (got {item['riskScore']!r}, expected {expected_score})"
            )
            has_deterministic_mismatch = True

        expected_level = get_risk_level(expected_score)
        if item["riskLevel"] != expected_level:
            recoverable.append(
                f"cookie[{idx}]: riskLevel mismatch (got {item['riskLevel']!r}, expected {expected_level!r})"
            )
            has_deterministic_mismatch = True

        expected_rec = recommend_cookie(item["category"], expected_score)
        if item["recommendation"] not in VALID_RECOMMENDATIONS or item["recommendation"] != expected_rec:
            recoverable.append(
                f"cookie[{idx}]: recommendation mismatch (got {item['recommendation']!r}, expected {expected_rec!r})"
            )
            has_deterministic_mismatch = True

        expected_reason = get_recommendation_reason(item["category"], expected_score)
        if item["recommendationReason"] != expected_reason:
            recoverable.append(f"cookie[{idx}]: recommendationReason mismatch")
            has_deterministic_mismatch = True

        expl = str(item["aiExplanation"]).strip()
        if not expl or expl in MISSING_EXPLANATION_MARKERS:
            recoverable.append(f"cookie[{idx}]: missing or unavailable AI explanation")
            has_missing_explanation = True

    if fatal:
        return VerificationReport(
            passed=False,
            route="terminate_error",
            fatal_issues=fatal,
            recoverable_issues=recoverable,
            warnings=warnings,
        )
    if has_missing_fields:
        return VerificationReport(
            passed=False,
            route="rescan_cookies",
            recoverable_issues=recoverable,
            warnings=warnings,
        )
    if has_deterministic_mismatch:
        return VerificationReport(
            passed=False,
            route="recompute_deterministic",
            recoverable_issues=recoverable,
            warnings=warnings,
        )
    if has_missing_explanation:
        return VerificationReport(
            passed=False,
            route="retry_explanations",
            recoverable_issues=recoverable,
            warnings=warnings,
        )

    return VerificationReport(passed=True, route="finalize", warnings=warnings)


def verify_policy_analysis_results(
    payload: dict[str, Any],
    *,
    validator: UrlValidator | None = None,
    can_retrieve_more: bool = False,
) -> VerificationReport:
    """Deterministically verify policy analysis URL, evidence, citations, and topic coverage."""
    active_validator = validator or UrlValidator()
    fatal: list[str] = []
    recoverable: list[str] = []
    warnings: list[str] = []

    policy_url = payload.get("policyUrl", "")
    try:
        active_validator.validate(policy_url)
    except UrlValidationError as exc:
        fatal.append(f"Invalid policy URL: {exc}")

    total_chars = int(payload.get("totalCharacters", 0) or 0)
    if total_chars <= 0:
        fatal.append("Extracted policy text is empty or unavailable.")

    evidence = payload.get("evidence") or []
    if not isinstance(evidence, list) or len(evidence) == 0:
        fatal.append("Retrieved policy evidence is empty.")

    if fatal:
        return VerificationReport(
            passed=False,
            route="terminate_error",
            fatal_issues=fatal,
        )

    analysis = str(payload.get("analysis", "") or "").strip()
    if not analysis or analysis in MISSING_POLICY_MARKERS:
        recoverable.append("Policy summary is missing or temporarily unavailable.")
        return VerificationReport(
            passed=False,
            route="retry_analysis",
            recoverable_issues=recoverable,
        )

    # Evidence citation consistency: reject references beyond len(evidence).
    max_excerpt = len(evidence)
    for match in _EXCERPT_REF_RE.finditer(analysis):
        ref_num = int(match.group(1))
        if ref_num < 1 or ref_num > max_excerpt:
            recoverable.append(
                f"Summary references Excerpt {ref_num}, but only {max_excerpt} excerpt(s) exist."
            )

    # Heuristic unsupported-claim checks (advisory warnings — never a guarantee of truth).
    lower_evidence = "\n".join(str(chunk) for chunk in evidence).lower()
    lower_analysis = analysis.lower()
    for match in _DURATION_CLAIM_RE.finditer(analysis):
        phrase = match.group(0).lower()
        if phrase not in lower_evidence:
            warnings.append(
                f"Potential unsupported duration claim not found verbatim in evidence: {phrase!r}."
            )
    for term in _LAW_TERMS:
        if term in lower_analysis and term not in lower_evidence:
            warnings.append(
                f"Summary mentions {term.upper()}, which does not appear in retrieved excerpts."
            )

    _covered, missing_topics = evaluate_topic_coverage(evidence)
    if missing_topics and can_retrieve_more:
        recoverable.append("Missing evidence for topic(s): " + ", ".join(missing_topics))
        return VerificationReport(
            passed=False,
            route="retrieve_additional",
            recoverable_issues=recoverable,
            warnings=warnings,
            missing_topics=missing_topics,
        )

    if recoverable:
        return VerificationReport(
            passed=False,
            route="retry_analysis",
            recoverable_issues=recoverable,
            warnings=warnings,
            missing_topics=missing_topics,
        )

    if missing_topics:
        warnings.append("Topics not clearly covered by evidence: " + ", ".join(missing_topics))

    return VerificationReport(
        passed=True,
        route="finalize",
        warnings=warnings,
        missing_topics=missing_topics,
    )


class CorrectiveWorkflowState(TypedDict, total=False):
    """State for the LangGraph verification + bounded corrective loop."""

    mode: Literal["cookie_scan", "policy_analyze"]
    payload: Any
    report: dict[str, Any]
    route: CorrectiveRoute
    step_count: int
    max_steps: int
    retry_count: int
    max_retries: int
    additional_retrievals: int
    max_additional_retrievals: int
    started_at: float
    deadline_seconds: float
    traces: list[dict[str, Any]]
    status: str


class VerificationAgent:
    """LangGraph Verification Agent with corrective routing and sanitized traces."""

    def __init__(
        self,
        *,
        validator: UrlValidator | None = None,
        corrective_handler: Callable[[CorrectiveRoute, Any], Awaitable[Any]] | None = None,
        max_retries: int = 1,
        max_steps: int = 6,
        max_additional_retrievals: int = 1,
        deadline_seconds: float = 60.0,
        now_epoch: int | None = None,
    ) -> None:
        self._validator = validator or UrlValidator()
        self._corrective_handler = corrective_handler
        self._max_retries = max(0, min(max_retries, 3))
        self._max_steps = max(1, min(max_steps, 12))
        self._max_additional_retrievals = max(0, min(max_additional_retrievals, 2))
        self._deadline_seconds = max(0.0, min(deadline_seconds, 180.0))
        self._now_epoch = now_epoch

    def _trace(
        self,
        state: CorrectiveWorkflowState,
        *,
        node: str,
        tool: str,
        decision: str,
        status: str,
        issue_count: int,
    ) -> list[dict[str, Any]]:
        traces = list(state.get("traces", []))
        entry = ExecutionTraceEntry(
            step=state.get("step_count", 0) + 1,
            node=node,
            tool=tool,
            decision=decision,
            status=status,
            retry_count=state.get("retry_count", 0),
            issue_count=issue_count,
        )
        traces.append(entry.model_dump())
        return traces

    def build_graph(self) -> Any:
        """Compile the Verification -> Corrective Action -> Re-verify LangGraph."""
        graph = StateGraph(CorrectiveWorkflowState)

        async def verify_node(state: CorrectiveWorkflowState) -> dict[str, Any]:
            step = state.get("step_count", 0)
            if time.monotonic() - state.get("started_at", time.monotonic()) >= state.get(
                "deadline_seconds", self._deadline_seconds
            ):
                report = VerificationReport(
                    passed=False,
                    route="terminate_error",
                    fatal_issues=["Verification deadline exceeded."],
                )
                return {
                    "report": report.model_dump(),
                    "route": "terminate_error",
                    "step_count": step + 1,
                    "traces": self._trace(
                        state,
                        node="verify",
                        tool="deadline_guard",
                        decision="terminate_error",
                        status="failed",
                        issue_count=1,
                    ),
                }

            if step >= state.get("max_steps", self._max_steps):
                report = VerificationReport(
                    passed=False,
                    route="terminate_error",
                    fatal_issues=["Maximum verification step count exceeded."],
                )
                return {
                    "report": report.model_dump(),
                    "route": "terminate_error",
                    "step_count": step + 1,
                    "traces": self._trace(
                        state,
                        node="verify",
                        tool="step_guard",
                        decision="terminate_error",
                        status="failed",
                        issue_count=1,
                    ),
                }

            mode = state["mode"]
            if mode == "cookie_scan":
                report = verify_cookie_analysis_results(
                    state.get("payload", []),
                    now_epoch=self._now_epoch,
                )
                tool_name = "verify_cookie_analysis"
            else:
                can_more = state.get("additional_retrievals", 0) < state.get(
                    "max_additional_retrievals", self._max_additional_retrievals
                )
                report = verify_policy_analysis_results(
                    state.get("payload", {}),
                    validator=self._validator,
                    can_retrieve_more=can_more,
                )
                tool_name = "verify_policy_analysis"

            route = report.route
            retries_left = state.get("retry_count", 0) < state.get("max_retries", self._max_retries)
            if route != "finalize" and route != "terminate_error":
                if self._corrective_handler is None:
                    route = "terminate_error"
                elif route != "retrieve_additional" and not retries_left:
                    # Exhausted retries: finalize gracefully with warnings when only
                    # soft explanation fallback remains; else terminate with error.
                    if route in {"retry_explanations", "retry_analysis"}:
                        route = "finalize"
                        report.warnings.append(
                            "Retry budget exhausted; returning best available output with fallback."
                        )
                    else:
                        route = "terminate_error"

            issue_count = len(report.fatal_issues) + len(report.recoverable_issues)
            return {
                "report": report.model_dump(),
                "route": route,
                "step_count": step + 1,
                "traces": self._trace(
                    state,
                    node="verify",
                    tool=tool_name,
                    decision=route,
                    status="passed" if route == "finalize" else "needs_action",
                    issue_count=issue_count,
                ),
            }

        async def apply_correction(state: CorrectiveWorkflowState) -> dict[str, Any]:
            route = state["route"]
            assert self._corrective_handler is not None
            updated_payload = await self._corrective_handler(route, state.get("payload"))

            updates: dict[str, Any] = {
                "payload": updated_payload,
                "step_count": state.get("step_count", 0) + 1,
                "traces": self._trace(
                    state,
                    node="correct",
                    tool=route,
                    decision="reverify",
                    status="applied",
                    issue_count=0,
                ),
            }
            if route == "retrieve_additional":
                updates["additional_retrievals"] = state.get("additional_retrievals", 0) + 1
            else:
                updates["retry_count"] = state.get("retry_count", 0) + 1
            return updates

        async def finalize_node(state: CorrectiveWorkflowState) -> dict[str, Any]:
            return {
                "status": "completed",
                "traces": self._trace(
                    state,
                    node="finalize",
                    tool="output_gate",
                    decision="finalize",
                    status="completed",
                    issue_count=0,
                ),
            }

        async def terminate_node(state: CorrectiveWorkflowState) -> dict[str, Any]:
            return {
                "status": "failed",
                "traces": self._trace(
                    state,
                    node="terminate",
                    tool="error_gate",
                    decision="terminate_error",
                    status="failed",
                    issue_count=len(state.get("report", {}).get("fatal_issues", [])),
                ),
            }

        def choose_next(state: CorrectiveWorkflowState) -> str:
            route = state.get("route", "terminate_error")
            if route == "finalize":
                return "finalize"
            if route == "terminate_error":
                return "terminate"
            return "correct"

        graph.add_node("verify", verify_node)
        graph.add_node("correct", apply_correction)
        graph.add_node("finalize", finalize_node)
        graph.add_node("terminate", terminate_node)

        graph.add_edge(START, "verify")
        graph.add_conditional_edges(
            "verify",
            choose_next,
            {
                "finalize": "finalize",
                "correct": "correct",
                "terminate": "terminate",
            },
        )
        graph.add_edge("correct", "verify")
        graph.add_edge("finalize", END)
        graph.add_edge("terminate", END)

        return graph.compile()

    async def run(
        self,
        mode: Literal["cookie_scan", "policy_analyze"],
        payload: Any,
        *,
        recursion_limit: int = 20,
    ) -> CorrectiveWorkflowState:
        """Run verification and bounded corrective loop over `payload`."""
        compiled = self.build_graph()
        initial: CorrectiveWorkflowState = {
            "mode": mode,
            "payload": payload,
            "report": {},
            "route": "finalize",
            "step_count": 0,
            "max_steps": self._max_steps,
            "retry_count": 0,
            "max_retries": self._max_retries,
            "additional_retrievals": 0,
            "max_additional_retrievals": self._max_additional_retrievals,
            "started_at": time.monotonic(),
            "deadline_seconds": self._deadline_seconds,
            "traces": [],
            "status": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
