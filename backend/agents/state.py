"""Typed shared state for CookieLens LangGraph agent workflows.

Security invariant:
Actual cookie values, database passwords, API keys, and credentials MUST NEVER
be stored inside agent state.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

OperationType = Literal["cookie_scan", "policy_discover", "policy_analyze"]
VALID_OPERATIONS: frozenset[str] = frozenset(
    {"cookie_scan", "policy_discover", "policy_analyze"}
)

FORBIDDEN_STATE_KEYS: frozenset[str] = frozenset(
    {
        "value",
        "cookie_value",
        "cookieValue",
        "password",
        "db_password",
        "api_key",
        "groq_api_key",
        "authorization",
    }
)


class CookieLensState(TypedDict, total=False):
    """Typed shared state passed between LangGraph nodes."""

    operation: str
    website_url: str
    policy_url: str
    final_url: str
    objective: str
    selected_tool: str
    execution_plan: list[str]
    cookie_metadata: list[dict[str, Any]]
    classification_results: list[dict[str, Any]]
    risk_results: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    policy_text: str
    policy_total_characters: int
    policy_evidence: list[str]
    policy_context: str
    ai_analysis: Any
    tool_status: dict[str, str]
    verification_results: dict[str, Any]
    retry_count: int
    max_retries: int
    errors: list[str]
    warnings: list[str]
    final_response: Any
    terminated_reason: str


def sanitize_state_cookies(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip any forbidden secret/value keys before storing cookie dicts in state."""
    sanitized: list[dict[str, Any]] = []
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        clean = {k: v for k, v in cookie.items() if k not in FORBIDDEN_STATE_KEYS}
        sanitized.append(clean)
    return sanitized


def state_contains_forbidden_keys(cookies: list[dict[str, Any]]) -> bool:
    """Return True if any cookie metadata entry contains a forbidden key."""
    return any(
        isinstance(cookie, dict) and any(k in FORBIDDEN_STATE_KEYS for k in cookie)
        for cookie in cookies
    )


def create_initial_state(
    operation: str,
    *,
    website_url: str = "",
    policy_url: str = "",
    objective: str = "",
    max_retries: int = 1,
) -> CookieLensState:
    """Create a clean, secret-free initial state for a LangGraph workflow run."""
    return CookieLensState(
        operation=operation,
        website_url=website_url,
        policy_url=policy_url,
        final_url="",
        objective=objective,
        selected_tool="",
        execution_plan=[],
        cookie_metadata=[],
        classification_results=[],
        risk_results=[],
        recommendations=[],
        policy_text="",
        policy_total_characters=0,
        policy_evidence=[],
        policy_context="",
        ai_analysis=None,
        tool_status={},
        verification_results={},
        retry_count=0,
        max_retries=max(0, min(max_retries, 3)),
        errors=[],
        warnings=[],
        final_response=None,
        terminated_reason="",
    )
