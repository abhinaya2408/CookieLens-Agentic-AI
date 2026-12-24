"""CookieLens LangGraph Supervisor Agent with Groq structured decisions & deterministic fallback.

Architecture differences vs. original Spring Boot application:
- Original Spring Boot controllers called a fixed linear sequence (`validate -> scan -> classify -> ...`).
- This supervisor uses LangGraph to interpret the user objective, emit a structured validated
  decision (`SupervisorDecision`), delegate strictly to the authorized specialized workflow
  (`cookie_scan`, `policy_discover`, or `policy_analyze`), observe tool/verification outputs,
  and decide whether to retry (within bounded retry/step/deadline budgets) or terminate safely.
- When Groq is unavailable, returns invalid JSON, or proposes any out-of-scope/disallowed tool
  (e.g. policy tools during a cookie scan, shell, or SQL), the supervisor falls back deterministically.
- Hard guards (deadline, step limit, unsupported operation, completed state) run deterministically
  to avoid unnecessary LLM calls.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.agents.registry import CookieLensToolRegistry, build_default_tool_registry
from backend.agents.state import VALID_OPERATIONS
from backend.services.groq_client import GroqService
from backend.utils.browser_security import validate_agent_target_url
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.supervisor")

SupervisorAction = Literal[
    "delegate_cookie_scan",
    "delegate_policy_discover",
    "delegate_policy_analyze",
    "retry_current",
    "finalize_success",
    "finalize_error",
]

DecisionSource = Literal["llm", "deterministic", "fallback"]

ALLOWED_DELEGATIONS: dict[str, SupervisorAction] = {
    "cookie_scan": "delegate_cookie_scan",
    "policy_discover": "delegate_policy_discover",
    "policy_analyze": "delegate_policy_analyze",
}

PRIMARY_TOOL_BY_OPERATION: dict[str, str] = {
    "cookie_scan": "detect_website_cookies",
    "policy_discover": "discover_privacy_policy",
    "policy_analyze": "extract_privacy_policy_text",
}

OPERATION_OBJECTIVES: dict[str, str] = {
    "cookie_scan": "Analyze website cookies safely with deterministic risk scoring and advisory recommendations.",
    "policy_discover": "Discover and validate the website's probable privacy policy URL.",
    "policy_analyze": "Extract, retrieve, and summarize privacy policy excerpts grounded in evidence.",
}

TRANSIENT_ERROR_MARKERS: tuple[str, ...] = (
    "unable to scan",
    "unable to discover",
    "unable to extract",
    "temporarily unavailable",
    "timeout",
    "timed out",
)

SUPERVISOR_SYSTEM_PROMPT = (
    "You are the CookieLens Supervisor Agent. Return ONLY a valid JSON object matching: "
    '{"action": "<allowed_action>", "target_tool": "<allowed_tool_or_null>", '
    '"objective_summary": "<short summary>", "rationale": "<short rationale>", '
    '"plan": ["step1", "step2"]}. '
    "Never propose shell commands, SQL, unvalidated URLs, or tools outside the allowed list. "
    "Respect the user-selected operation strictly."
)


class SupervisorDecision(BaseModel):
    """Structured, validated supervisor decision schema."""

    model_config = ConfigDict(extra="forbid")

    action: SupervisorAction
    target_tool: str | None = None
    objective_summary: str = Field(..., max_length=240)
    rationale: str = Field(..., max_length=300)
    plan: list[str] = Field(default_factory=list, max_length=10)
    decision_source: DecisionSource = "deterministic"


class SupervisorState(TypedDict, total=False):
    """Typed state managed by the CookieLens Supervisor LangGraph."""

    operation: str
    website_url: str
    policy_url: str
    objective: str
    execution_plan: list[str]
    selected_action: str
    selected_tool: str
    decision_history: list[dict[str, Any]]
    tool_status: dict[str, str]
    verification_results: dict[str, Any]
    observation_summary: str
    delegated_once: bool
    step_count: int
    max_steps: int
    retry_count: int
    max_retries: int
    started_at: float
    deadline_seconds: float
    errors: list[str]
    warnings: list[str]
    final_response: Any
    terminated_reason: str


def _is_retryable_error(errors: list[str]) -> bool:
    if not errors:
        return False
    latest = errors[-1].lower()
    return any(marker in latest for marker in TRANSIENT_ERROR_MARKERS)


def validate_supervisor_decision(
    decision: SupervisorDecision,
    *,
    operation: str,
    registry: CookieLensToolRegistry,
) -> tuple[bool, str]:
    """Verify a supervisor decision stays strictly within operation and tool allowlists."""
    if operation not in VALID_OPERATIONS:
        return False, "Unsupported operation"

    expected_delegation = ALLOWED_DELEGATIONS[operation]
    allowed_actions = {
        expected_delegation,
        "retry_current",
        "finalize_success",
        "finalize_error",
    }
    if decision.action not in allowed_actions:
        return False, f"Action {decision.action!r} is disallowed for operation {operation!r}"

    if decision.target_tool is not None and not registry.is_allowed(operation, decision.target_tool):
        return (
            False,
            f"Tool {decision.target_tool!r} is not permitted for operation {operation!r}",
        )

    return True, "ok"


def parse_llm_decision_json(raw_text: str | None) -> SupervisorDecision | None:
    """Strictly parse and validate a JSON `SupervisorDecision` emitted by Groq."""
    if not raw_text or not isinstance(raw_text, str):
        return None
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data["decision_source"] = "llm"
    try:
        return SupervisorDecision.model_validate(data)
    except ValidationError:
        return None


def deterministic_supervisor_decision(
    state: SupervisorState,
    registry: CookieLensToolRegistry,
    *,
    source: DecisionSource = "deterministic",
) -> SupervisorDecision:
    """Deterministic safe routing used for hard guards and LLM fallback."""
    operation = state.get("operation", "")
    step_count = state.get("step_count", 0)
    max_steps = state.get("max_steps", 6)
    retry_count = state.get("retry_count", 0)
    max_retries = state.get("max_retries", 1)
    started_at = state.get("started_at", time.monotonic())
    deadline_seconds = state.get("deadline_seconds", 90.0)
    errors = state.get("errors", [])
    verification = state.get("verification_results", {})

    if operation not in VALID_OPERATIONS:
        return SupervisorDecision(
            action="finalize_error",
            objective_summary="Reject unsupported operation",
            rationale=f"Unsupported operation: {operation!r}",
            plan=["finalize_error"],
            decision_source=source,
        )

    if time.monotonic() - started_at >= deadline_seconds:
        return SupervisorDecision(
            action="finalize_error",
            objective_summary="Stop due to execution deadline",
            rationale="Execution deadline exceeded.",
            plan=["finalize_error"],
            decision_source=source,
        )

    if step_count >= max_steps:
        return SupervisorDecision(
            action="finalize_error",
            objective_summary="Stop due to step limit",
            rationale="Maximum supervisor step count reached.",
            plan=["finalize_error"],
            decision_source=source,
        )

    if verification.get("passed") and state.get("final_response") is not None and not errors:
        return SupervisorDecision(
            action="finalize_success",
            objective_summary=OPERATION_OBJECTIVES[operation],
            rationale="Specialized agent completed and passed verification.",
            plan=["finalize_success"],
            decision_source=source,
        )

    if errors:
        if _is_retryable_error(errors) and retry_count < max_retries:
            primary_tool = PRIMARY_TOOL_BY_OPERATION[operation]
            return SupervisorDecision(
                action="retry_current",
                target_tool=primary_tool if registry.is_allowed(operation, primary_tool) else None,
                objective_summary=OPERATION_OBJECTIVES[operation],
                rationale="Transient failure observed; bounded retry permitted.",
                plan=[ALLOWED_DELEGATIONS[operation], "observe_result"],
                decision_source=source,
            )
        return SupervisorDecision(
            action="finalize_error",
            objective_summary=OPERATION_OBJECTIVES[operation],
            rationale="Unrecoverable error or retry budget exhausted.",
            plan=["finalize_error"],
            decision_source=source,
        )

    if not state.get("delegated_once", False):
        primary_tool = PRIMARY_TOOL_BY_OPERATION[operation]
        return SupervisorDecision(
            action=ALLOWED_DELEGATIONS[operation],
            target_tool=primary_tool if registry.is_allowed(operation, primary_tool) else None,
            objective_summary=OPERATION_OBJECTIVES[operation],
            rationale=f"Delegate strictly to authorized {operation} workflow.",
            plan=[ALLOWED_DELEGATIONS[operation], "observe_result", "finalize_success"],
            decision_source=source,
        )

    return SupervisorDecision(
        action="finalize_error",
        objective_summary=OPERATION_OBJECTIVES[operation],
        rationale="Incomplete workflow result observed without recoverable error.",
        plan=["finalize_error"],
        decision_source=source,
    )


class CookieLensSupervisor:
    """LangGraph Supervisor orchestrating specialized CookieLens workflows safely."""

    def __init__(
        self,
        *,
        registry: CookieLensToolRegistry | None = None,
        groq_service: GroqService | None = None,
        validator: UrlValidator | None = None,
        max_steps: int = 6,
        max_retries: int = 1,
        deadline_seconds: float = 90.0,
        enable_llm_routing: bool = True,
    ) -> None:
        self._registry = registry or build_default_tool_registry()
        self._groq_service = groq_service or GroqService()
        self._validator = validator or UrlValidator()
        self._max_steps = max(1, min(max_steps, 12))
        self._max_retries = max(0, min(max_retries, 3))
        self._deadline_seconds = max(0.0, min(deadline_seconds, 300.0))
        self._enable_llm_routing = enable_llm_routing

    def _should_consult_llm(self, state: SupervisorState) -> bool:
        """Avoid unnecessary LLM calls for trivial/hard-guarded state transitions."""
        if not self._enable_llm_routing or not self._groq_service.is_configured:
            return False
        operation = state.get("operation", "")
        if operation not in VALID_OPERATIONS:
            return False
        if state.get("step_count", 0) >= state.get("max_steps", self._max_steps):
            return False
        if time.monotonic() - state.get("started_at", time.monotonic()) >= state.get(
            "deadline_seconds", self._deadline_seconds
        ):
            return False
        # Skip LLM when outcome is already verified complete.
        if (
            state.get("verification_results", {}).get("passed")
            and state.get("final_response") is not None
            and not state.get("errors")
        ):
            return False
        # Skip LLM on first deterministic delegation when there are no errors or custom recovery needed.
        if not state.get("delegated_once", False) and not state.get("errors"):
            return False
        # Consult LLM when interpreting failed/incomplete observations for recovery decisions.
        return True

    async def _ask_llm_decision(self, state: SupervisorState) -> SupervisorDecision | None:
        operation = state.get("operation", "")
        allowed_tools = sorted(self._registry.allowed_tools_for(operation))
        allowed_actions = [
            ALLOWED_DELEGATIONS[operation],
            "retry_current",
            "finalize_success",
            "finalize_error",
        ]
        prompt = (
            f"Operation: {operation}\n"
            f"Objective: {state.get('objective', OPERATION_OBJECTIVES.get(operation, ''))}\n"
            f"Allowed actions: {allowed_actions}\n"
            f"Allowed tools: {allowed_tools}\n"
            f"Step: {state.get('step_count', 0)}/{state.get('max_steps', self._max_steps)}\n"
            f"Retries: {state.get('retry_count', 0)}/{state.get('max_retries', self._max_retries)}\n"
            f"Observation: {state.get('observation_summary', 'none')}\n"
            f"Errors: {state.get('errors', [])}\n"
            f"Verification passed: {state.get('verification_results', {}).get('passed', False)}\n"
        )
        raw = await self._groq_service._apost_chat_completion(
            f"{SUPERVISOR_SYSTEM_PROMPT}\n\n{prompt}",
            unavailable_msg="",
            temp_unavailable_msg="",
        )
        decision = parse_llm_decision_json(raw)
        if decision is None:
            logger.warning("Supervisor LLM returned invalid JSON decision; using deterministic fallback")
            return None

        valid, reason = validate_supervisor_decision(
            decision,
            operation=operation,
            registry=self._registry,
        )
        if not valid:
            logger.warning("Supervisor rejected disallowed LLM decision (%s); falling back", reason)
            return None
        return decision

    async def decide_next_step(self, state: SupervisorState) -> SupervisorDecision:
        """Select the next validated action using hard guards, optional Groq, and safe fallback."""
        if self._should_consult_llm(state):
            llm_decision = await self._ask_llm_decision(state)
            if llm_decision is not None:
                return llm_decision
            return deterministic_supervisor_decision(state, self._registry, source="fallback")

        return deterministic_supervisor_decision(state, self._registry, source="deterministic")

    def build_graph(self) -> Any:
        """Compile the Supervisor LangGraph coordinating specialized CookieLens workflows."""
        graph = StateGraph(SupervisorState)

        async def supervisor_plan(state: SupervisorState) -> dict[str, Any]:
            decision = await self.decide_next_step(state)
            history = list(state.get("decision_history", []))
            history.append(decision.model_dump())

            terminated = state.get("terminated_reason", "")
            errors = list(state.get("errors", []))
            if decision.action == "finalize_error":
                if "deadline" in decision.rationale.lower():
                    terminated = "deadline_exceeded"
                    errors.append("Execution deadline exceeded.")
                elif "step count" in decision.rationale.lower():
                    terminated = "max_steps_exceeded"
                    errors.append("Maximum supervisor step count reached.")
                elif not terminated:
                    terminated = "error"
            elif decision.action == "finalize_success":
                terminated = "completed"

            return {
                "selected_action": decision.action,
                "selected_tool": decision.target_tool or "",
                "objective": decision.objective_summary,
                "execution_plan": decision.plan,
                "decision_history": history,
                "step_count": state.get("step_count", 0) + 1,
                "terminated_reason": terminated,
                "errors": errors,
            }

        async def _delegate(state: SupervisorState, *, is_retry: bool) -> dict[str, Any]:
            operation = state["operation"]
            target = (
                state.get("policy_url", "")
                if operation == "policy_analyze"
                else state.get("website_url", "")
            )
            try:
                validate_agent_target_url(target, self._validator)
            except UrlValidationError as exc:
                return {
                    "delegated_once": True,
                    "errors": [str(exc)],
                    "verification_results": {"passed": False},
                    "observation_summary": f"URL validation rejected target: {exc}",
                    "terminated_reason": "invalid_url",
                }

            from backend.workflows.cookielens_graph import run_cookielens_workflow

            result = await run_cookielens_workflow(
                operation,
                website_url=state.get("website_url", ""),
                policy_url=state.get("policy_url", ""),
                registry=self._registry,
                validator=self._validator,
                max_retries=0,  # Retry budget is controlled by the supervisor.
            )

            updates: dict[str, Any] = {
                "delegated_once": True,
                "tool_status": result.get("tool_status", {}),
                "verification_results": result.get("verification_results", {}),
                "errors": list(result.get("errors", [])),
                "warnings": list(result.get("warnings", [])),
                "final_response": result.get("final_response"),
                "terminated_reason": result.get("terminated_reason", ""),
                "observation_summary": (
                    f"Delegated {operation}: terminated={result.get('terminated_reason')}, "
                    f"passed={result.get('verification_results', {}).get('passed', False)}, "
                    f"errors={len(result.get('errors', []))}"
                ),
            }
            if is_retry:
                updates["retry_count"] = state.get("retry_count", 0) + 1
            return updates

        async def delegate_cookie_scan(state: SupervisorState) -> dict[str, Any]:
            return await _delegate(state, is_retry=False)

        async def delegate_policy_discover(state: SupervisorState) -> dict[str, Any]:
            return await _delegate(state, is_retry=False)

        async def delegate_policy_analyze(state: SupervisorState) -> dict[str, Any]:
            return await _delegate(state, is_retry=False)

        async def retry_current(state: SupervisorState) -> dict[str, Any]:
            return await _delegate(state, is_retry=True)

        async def finalize_error(state: SupervisorState) -> dict[str, Any]:
            errors = state.get("errors", [])
            detail = errors[-1] if errors else "Workflow terminated without completion."
            return {
                "final_response": {"detail": detail},
                "terminated_reason": state.get("terminated_reason") or "error",
            }

        def route_action(state: SupervisorState) -> str:
            return state.get("selected_action", "finalize_error")

        graph.add_node("supervisor_plan", supervisor_plan)
        graph.add_node("delegate_cookie_scan", delegate_cookie_scan)
        graph.add_node("delegate_policy_discover", delegate_policy_discover)
        graph.add_node("delegate_policy_analyze", delegate_policy_analyze)
        graph.add_node("retry_current", retry_current)
        graph.add_node("finalize_error", finalize_error)

        graph.add_edge(START, "supervisor_plan")
        graph.add_conditional_edges(
            "supervisor_plan",
            route_action,
            {
                "delegate_cookie_scan": "delegate_cookie_scan",
                "delegate_policy_discover": "delegate_policy_discover",
                "delegate_policy_analyze": "delegate_policy_analyze",
                "retry_current": "retry_current",
                "finalize_success": END,
                "finalize_error": "finalize_error",
            },
        )
        graph.add_edge("delegate_cookie_scan", "supervisor_plan")
        graph.add_edge("delegate_policy_discover", "supervisor_plan")
        graph.add_edge("delegate_policy_analyze", "supervisor_plan")
        graph.add_edge("retry_current", "supervisor_plan")
        graph.add_edge("finalize_error", END)

        return graph.compile()

    async def run(
        self,
        operation: str,
        *,
        website_url: str = "",
        policy_url: str = "",
        objective: str = "",
        recursion_limit: int = 24,
    ) -> SupervisorState:
        """Execute the supervisor graph with explicit step, retry, and deadline bounds."""
        compiled = self.build_graph()
        initial: SupervisorState = {
            "operation": operation,
            "website_url": website_url,
            "policy_url": policy_url,
            "objective": objective or OPERATION_OBJECTIVES.get(operation, ""),
            "execution_plan": [],
            "selected_action": "",
            "selected_tool": "",
            "decision_history": [],
            "tool_status": {},
            "verification_results": {},
            "observation_summary": "initial",
            "delegated_once": False,
            "step_count": 0,
            "max_steps": self._max_steps,
            "retry_count": 0,
            "max_retries": self._max_retries,
            "started_at": time.monotonic(),
            "deadline_seconds": self._deadline_seconds,
            "errors": [],
            "warnings": [],
            "final_response": None,
            "terminated_reason": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
