"""Specialized LangGraph agent for deterministic privacy risk scoring & recommendations.

Coordinates:
- `calculate_privacy_risk` (exact `PrivacyRiskService.java` weights/thresholds/cap)
- `recommend_cookie_action` (exact `RecommendationService.java` precedence & reasons)

Guarantees:
- Zero LLM calls; the LLM can never override risk scores or recommendations.
- Never fabricates missing fields — routes back to `cookie_detection`,
  `cookie_classification`, or `cookie_party` when required inputs are absent.
- Verifies score bounds (0..100), risk-level thresholds, recommendation precedence,
  exact recommendation reasons, and required user-facing fields.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agents.registry import CookieLensToolRegistry, ToolPermissionError
from backend.agents.state import sanitize_state_cookies
from backend.services.privacy_risk import get_risk_level
from backend.services.recommendation import get_recommendation_reason, recommend_cookie

RouteTarget = Literal[
    "completed",
    "cookie_detection",
    "cookie_classification",
    "cookie_party",
    "verification_failed",
]

REQUIRED_DETECTION_KEYS = ("name", "domain", "secure", "httpOnly", "expires")
REQUIRED_OUTPUT_KEYS = (
    "riskScore",
    "riskLevel",
    "recommendation",
    "recommendationReason",
)


class PrivacyRiskAgentState(TypedDict, total=False):
    """Typed shared state for the Privacy Risk and Recommendation Agent."""

    cookies: list[dict[str, Any]]
    missing_fields: list[dict[str, Any]]
    route_target: RouteTarget
    results: list[dict[str, Any]]
    verification_results: dict[str, Any]
    errors: list[str]
    status: str


def inspect_required_fields(
    cookies: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], RouteTarget | None]:
    """Validate presence of required metadata without fabricating missing values."""
    missing: list[dict[str, Any]] = []
    earliest_route: RouteTarget | None = None

    for idx, cookie in enumerate(cookies):
        det_missing = [
            key
            for key in REQUIRED_DETECTION_KEYS
            if key not in cookie or cookie[key] is None
        ]
        if det_missing:
            missing.append({"index": idx, "fields": det_missing, "route": "cookie_detection"})
            earliest_route = "cookie_detection"
            continue

        if not isinstance(cookie["secure"], bool) or not isinstance(cookie["httpOnly"], bool):
            missing.append(
                {
                    "index": idx,
                    "fields": ["secure/httpOnly boolean"],
                    "route": "cookie_detection",
                }
            )
            earliest_route = "cookie_detection"
            continue

        if not cookie.get("category"):
            missing.append({"index": idx, "fields": ["category"], "route": "cookie_classification"})
            if earliest_route is None:
                earliest_route = "cookie_classification"
            continue

        if not cookie.get("party"):
            missing.append({"index": idx, "fields": ["party"], "route": "cookie_party"})
            if earliest_route is None:
                earliest_route = "cookie_party"

    return missing, earliest_route


def verify_risk_and_recommendation(item: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify exact numeric bounds, thresholds, precedence, reasons, and required fields."""
    issues: list[str] = []
    for key in REQUIRED_OUTPUT_KEYS:
        if key not in item:
            issues.append(f"Missing required field: {key}")
    if issues:
        return False, issues

    score = item["riskScore"]
    level = item["riskLevel"]
    rec = item["recommendation"]
    reason = item["recommendationReason"]
    category = item.get("category")

    if not isinstance(score, int) or isinstance(score, bool) or not (0 <= score <= 100):
        issues.append(f"Risk score out of bounds: {score!r}")
        return False, issues

    expected_level = get_risk_level(score)
    if level != expected_level:
        issues.append(f"Risk level mismatch: got {level!r}, expected {expected_level!r}")

    expected_rec = recommend_cookie(category, score)
    if rec != expected_rec:
        issues.append(f"Recommendation mismatch: got {rec!r}, expected {expected_rec!r}")

    expected_reason = get_recommendation_reason(category, score)
    if reason != expected_reason:
        issues.append(f"Recommendation reason mismatch: got {reason!r}")

    return len(issues) == 0, issues


class PrivacyRiskRecommendationAgent:
    """Deterministic LangGraph agent running risk scoring + recommendation tools."""

    def __init__(self, registry: CookieLensToolRegistry) -> None:
        self._registry = registry

    def build_graph(self) -> Any:
        """Compile the Privacy Risk & Recommendation LangGraph (zero LLM calls)."""
        graph = StateGraph(PrivacyRiskAgentState)

        async def check_inputs(state: PrivacyRiskAgentState) -> dict[str, Any]:
            safe_cookies = sanitize_state_cookies(state.get("cookies", []))
            missing, earliest_route = inspect_required_fields(safe_cookies)
            if missing and earliest_route is not None:
                return {
                    "cookies": safe_cookies,
                    "missing_fields": missing,
                    "route_target": earliest_route,
                    "status": "missing_inputs",
                }
            return {
                "cookies": safe_cookies,
                "missing_fields": [],
                "route_target": "completed",
            }

        async def score_and_recommend(state: PrivacyRiskAgentState) -> dict[str, Any]:
            cookies = state.get("cookies", [])
            results: list[dict[str, Any]] = []
            try:
                for cookie in cookies:
                    risk_out = await self._registry.execute_tool(
                        "cookie_scan",
                        "calculate_privacy_risk",
                        {
                            "category": cookie["category"],
                            "party": cookie["party"],
                            "secure": cookie["secure"],
                            "httpOnly": cookie["httpOnly"],
                            "sameSite": cookie.get("sameSite"),
                            "expires": float(cookie["expires"]),
                        },
                    )
                    rec_out = await self._registry.execute_tool(
                        "cookie_scan",
                        "recommend_cookie_action",
                        {
                            "category": cookie["category"],
                            "riskScore": int(risk_out["riskScore"]),
                        },
                    )
                    enriched = dict(cookie)
                    enriched["riskScore"] = int(risk_out["riskScore"])
                    enriched["riskLevel"] = risk_out["riskLevel"]
                    enriched["recommendation"] = rec_out["recommendation"]
                    enriched["recommendationReason"] = rec_out["recommendationReason"]
                    results.append(enriched)
            except (ToolPermissionError, ValueError, KeyError) as exc:
                return {
                    "results": [],
                    "errors": [str(exc)],
                    "route_target": "verification_failed",
                    "status": "failed",
                }
            return {"results": results}

        async def verify_outputs(state: PrivacyRiskAgentState) -> dict[str, Any]:
            if state.get("errors"):
                return {
                    "verification_results": {"passed": False, "issues": state["errors"]},
                    "route_target": "verification_failed",
                    "status": "failed",
                }

            all_issues: list[str] = []
            for idx, item in enumerate(state.get("results", [])):
                ok, issues = verify_risk_and_recommendation(item)
                if not ok:
                    all_issues.extend(f"cookie[{idx}]: {issue}" for issue in issues)

            passed = len(all_issues) == 0
            return {
                "verification_results": {"passed": passed, "issues": all_issues},
                "errors": all_issues,
                "route_target": "completed" if passed else "verification_failed",
                "status": "completed" if passed else "failed",
            }

        async def return_missing_route(state: PrivacyRiskAgentState) -> dict[str, Any]:
            missing = state.get("missing_fields", [])
            route = state.get("route_target", "cookie_detection")
            return {
                "results": [],
                "verification_results": {"passed": False, "missingFields": missing},
                "errors": [f"Missing required inputs; route to {route}."],
                "status": "missing_inputs",
            }

        def route_after_check(state: PrivacyRiskAgentState) -> str:
            return (
                "return_missing_route"
                if state.get("missing_fields")
                else "score_and_recommend"
            )

        graph.add_node("check_inputs", check_inputs)
        graph.add_node("score_and_recommend", score_and_recommend)
        graph.add_node("verify_outputs", verify_outputs)
        graph.add_node("return_missing_route", return_missing_route)

        graph.add_edge(START, "check_inputs")
        graph.add_conditional_edges(
            "check_inputs",
            route_after_check,
            {
                "score_and_recommend": "score_and_recommend",
                "return_missing_route": "return_missing_route",
            },
        )
        graph.add_edge("score_and_recommend", "verify_outputs")
        graph.add_edge("verify_outputs", END)
        graph.add_edge("return_missing_route", END)

        return graph.compile()

    async def run(
        self,
        cookies: list[dict[str, Any]],
        *,
        recursion_limit: int = 12,
    ) -> PrivacyRiskAgentState:
        """Execute deterministic risk scoring & recommendation over classified cookies."""
        compiled = self.build_graph()
        initial: PrivacyRiskAgentState = {
            "cookies": cookies,
            "missing_fields": [],
            "route_target": "completed",
            "results": [],
            "verification_results": {},
            "errors": [],
            "status": "",
        }
        return await compiled.ainvoke(initial, config={"recursion_limit": recursion_limit})
