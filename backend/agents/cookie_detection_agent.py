"""Agentic Cookie Detection built with LangGraph (Observe -> Decide -> Act -> Evaluate).

Reuses the validated `detect_website_cookies` tool through `CookieLensToolRegistry`.
Guarantees:
- Never stores or returns actual cookie values.
- Never bypasses CAPTCHAs, authentication, consent banners, or anti-bot restrictions.
- Never assumes zero observed cookies means a website uses no cookies.
- Bounds retries (`max_retries <= 2`) and enforces a total execution deadline.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agents.registry import CookieLensToolRegistry, ToolPermissionError
from backend.agents.state import sanitize_state_cookies, state_contains_forbidden_keys
from backend.services.cookie_detector import CookieScanError
from backend.utils.browser_security import validate_agent_target_url
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.cookie_detection_agent")

DetectionAction = Literal[
    "scan_standard",
    "retry_extended_wait",
    "finish_success",
    "finish_with_limitations",
    "abort_error",
]

ACCESS_RESTRICTION_MARKERS: tuple[str, ...] = (
    "captcha",
    "403",
    "forbidden",
    "access denied",
    "anti-bot",
    "bot detection",
    "challenge",
    "authentication required",
    "login required",
)

ZERO_COOKIE_LIMITATION = (
    "Zero cookies were observed in this isolated scan. This does NOT mean the website "
    "uses no cookies — some cookies appear only after user interaction, consent choices, "
    "login, or longer loading times."
)

ACCESS_RESTRICTION_LIMITATION = (
    "Website access appears restricted (e.g., CAPTCHA, login, or anti-bot protection). "
    "CookieLens does not bypass access restrictions."
)

REDIRECT_NOTE_PREFIX = "Page redirected during scan"


class CookieDetectionAgentState(TypedDict, total=False):
    """Typed state for the Cookie Detection Agent."""

    objective: str
    website_url: str
    final_url: str
    action: str
    cookies: list[dict[str, Any]]
    allowed_requests: int
    blocked_requests: int
    redirect_checks: int
    redirected: bool
    attempt: int
    max_retries: int
    started_at: float
    deadline_seconds: float
    last_error: str
    error_kind: str
    observations: list[dict[str, Any]]
    limitations: list[str]
    completed_status: str


def classify_scan_error(error: Exception | str) -> str:
    """Categorize scan errors so the agent decides accurately whether retry is safe."""
    if isinstance(error, UrlValidationError):
        return "invalid_url"
    text = str(error).lower()
    if any(marker in text for marker in ACCESS_RESTRICTION_MARKERS):
        return "access_restricted"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if any(marker in text for marker in ("unable to scan", "browser", "crash", "target closed")):
        return "transient_browser"
    return "unknown"


def _has_budget(state: CookieDetectionAgentState) -> bool:
    attempt = state.get("attempt", 0)
    max_retries = state.get("max_retries", 1)
    started_at = state.get("started_at", time.monotonic())
    deadline = state.get("deadline_seconds", 60.0)
    retries_left = attempt <= max_retries
    within_deadline = (time.monotonic() - started_at) < deadline
    return retries_left and within_deadline


def decide_detection_action(state: CookieDetectionAgentState) -> DetectionAction:
    """Observe/evaluate current scan state and choose the next bounded action."""
    attempt = state.get("attempt", 0)
    if attempt == 0:
        return "scan_standard"

    error_kind = state.get("error_kind", "")
    last_error = state.get("last_error", "")

    if error_kind == "invalid_url":
        return "abort_error"

    if error_kind == "access_restricted":
        return "finish_with_limitations"

    if last_error:
        if error_kind in {"timeout", "transient_browser"} and _has_budget(state):
            return "retry_extended_wait"
        return "abort_error"

    cookies = state.get("cookies", [])
    if len(cookies) == 0:
        # Retry once on empty result if budget remains (handles slow-loading pages),
        # unless outbound requests were already blocked by security policy.
        if _has_budget(state) and state.get("blocked_requests", 0) == 0:
            return "retry_extended_wait"
        return "finish_with_limitations"

    return "finish_success"


class CookieDetectionAgent:
    """LangGraph agent orchestrating safe, observation-driven cookie detection."""

    def __init__(
        self,
        registry: CookieLensToolRegistry,
        *,
        validator: UrlValidator | None = None,
        max_retries: int = 1,
        deadline_seconds: float = 60.0,
    ) -> None:
        self._registry = registry
        self._validator = validator or UrlValidator()
        self._max_retries = max(0, min(max_retries, 2))
        self._deadline_seconds = max(0.0, min(deadline_seconds, 180.0))

    def build_graph(self) -> Any:
        """Compile the Observe -> Decide -> Act -> Evaluate LangGraph."""
        graph = StateGraph(CookieDetectionAgentState)

        async def decide_node(state: CookieDetectionAgentState) -> dict[str, Any]:
            action = decide_detection_action(state)
            return {"action": action}

        async def _act(state: CookieDetectionAgentState, *, label: str) -> dict[str, Any]:
            attempt = state.get("attempt", 0) + 1
            observations = list(state.get("observations", []))
            limitations = list(state.get("limitations", []))

            # Check deadline before launching a browser action.
            if time.monotonic() - state.get("started_at", time.monotonic()) >= state.get(
                "deadline_seconds", self._deadline_seconds
            ):
                observations.append({"attempt": attempt, "mode": label, "status": "deadline_exceeded"})
                return {
                    "attempt": attempt,
                    "last_error": "Execution deadline exceeded.",
                    "error_kind": "timeout",
                    "observations": observations,
                    "limitations": limitations,
                }

            try:
                validated_url = validate_agent_target_url(state["website_url"], self._validator)
                payload = await self._registry.execute_tool(
                    "cookie_scan",
                    "detect_website_cookies",
                    {"url": validated_url},
                )
            except (UrlValidationError, CookieScanError, ToolPermissionError) as exc:
                kind = classify_scan_error(exc)
                observations.append({"attempt": attempt, "mode": label, "error_kind": kind})
                if kind == "access_restricted" and ACCESS_RESTRICTION_LIMITATION not in limitations:
                    limitations.append(ACCESS_RESTRICTION_LIMITATION)
                return {
                    "attempt": attempt,
                    "last_error": str(exc),
                    "error_kind": kind,
                    "observations": observations,
                    "limitations": limitations,
                }

            safe_cookies = sanitize_state_cookies(payload.get("cookies", []))
            if state_contains_forbidden_keys(safe_cookies):
                raise RuntimeError("Forbidden secret key detected after sanitization.")

            final_url = payload.get("finalUrl", validated_url)
            redirect_checks = int(payload.get("redirectChecks", 0))
            redirected = final_url.rstrip("/") != validated_url.rstrip("/") or redirect_checks > 0
            if redirected:
                note = f"{REDIRECT_NOTE_PREFIX}: {validated_url} -> {final_url}."
                if note not in limitations:
                    limitations.append(note)

            blocked_requests = int(payload.get("blockedRequests", 0))
            if blocked_requests > 0:
                blocked_note = (
                    f"{blocked_requests} outbound request(s) were blocked by security validation."
                )
                if blocked_note not in limitations:
                    limitations.append(blocked_note)

            observations.append(
                {
                    "attempt": attempt,
                    "mode": label,
                    "cookie_count": len(safe_cookies),
                    "final_url": final_url,
                    "redirected": redirected,
                    "blocked_requests": blocked_requests,
                }
            )
            return {
                "attempt": attempt,
                "website_url": validated_url,
                "final_url": final_url,
                "cookies": safe_cookies,
                "allowed_requests": int(payload.get("allowedRequests", 0)),
                "blocked_requests": blocked_requests,
                "redirect_checks": redirect_checks,
                "redirected": redirected,
                "last_error": "",
                "error_kind": "",
                "observations": observations,
                "limitations": limitations,
            }

        async def scan_standard(state: CookieDetectionAgentState) -> dict[str, Any]:
            return await _act(state, label="scan_standard")

        async def retry_extended_wait(state: CookieDetectionAgentState) -> dict[str, Any]:
            return await _act(state, label="retry_extended_wait")

        async def finish_success(state: CookieDetectionAgentState) -> dict[str, Any]:
            return {"completed_status": "success"}

        async def finish_with_limitations(state: CookieDetectionAgentState) -> dict[str, Any]:
            limitations = list(state.get("limitations", []))
            if state.get("error_kind") == "access_restricted":
                if ACCESS_RESTRICTION_LIMITATION not in limitations:
                    limitations.append(ACCESS_RESTRICTION_LIMITATION)
                return {
                    "cookies": [],
                    "limitations": limitations,
                    "completed_status": "access_restricted",
                }
            if ZERO_COOKIE_LIMITATION not in limitations:
                limitations.append(ZERO_COOKIE_LIMITATION)
            return {
                "limitations": limitations,
                "completed_status": "partial_zero_cookies",
            }

        async def abort_error(state: CookieDetectionAgentState) -> dict[str, Any]:
            return {"completed_status": "failed"}

        def route_action(state: CookieDetectionAgentState) -> str:
            return state.get("action", "abort_error")

        graph.add_node("decide", decide_node)
        graph.add_node("scan_standard", scan_standard)
        graph.add_node("retry_extended_wait", retry_extended_wait)
        graph.add_node("finish_success", finish_success)
        graph.add_node("finish_with_limitations", finish_with_limitations)
        graph.add_node("abort_error", abort_error)

        graph.add_edge(START, "decide")
        graph.add_conditional_edges(
            "decide",
            route_action,
            {
                "scan_standard": "scan_standard",
                "retry_extended_wait": "retry_extended_wait",
                "finish_success": "finish_success",
                "finish_with_limitations": "finish_with_limitations",
                "abort_error": "abort_error",
            },
        )
        graph.add_edge("scan_standard", "decide")
        graph.add_edge("retry_extended_wait", "decide")
        graph.add_edge("finish_success", END)
        graph.add_edge("finish_with_limitations", END)
        graph.add_edge("abort_error", END)

        return graph.compile()

    async def run(
        self,
        website_url: str,
        *,
        objective: str = "Detect website cookies safely (metadata only).",
        recursion_limit: int = 16,
    ) -> CookieDetectionAgentState:
        """Execute the Cookie Detection Agent workflow with bounded retries & deadline."""
        compiled = self.build_graph()
        initial: CookieDetectionAgentState = {
            "objective": objective,
            "website_url": website_url,
            "final_url": "",
            "action": "",
            "cookies": [],
            "allowed_requests": 0,
            "blocked_requests": 0,
            "redirect_checks": 0,
            "redirected": False,
            "attempt": 0,
            "max_retries": self._max_retries,
            "started_at": time.monotonic(),
            "deadline_seconds": self._deadline_seconds,
            "last_error": "",
            "error_kind": "",
            "observations": [],
            "limitations": [],
            "completed_status": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
