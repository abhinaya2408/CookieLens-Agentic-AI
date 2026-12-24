"""Reusable LangGraph workflow nodes and conditional routing functions."""

from __future__ import annotations

from typing import Any

from backend.agents.registry import CookieLensToolRegistry, ToolPermissionError
from backend.agents.state import (
    VALID_OPERATIONS,
    CookieLensState,
    sanitize_state_cookies,
    state_contains_forbidden_keys,
)
from backend.services.cookie_detector import CookieScanError
from backend.services.groq_client import MSG_POLICY_TEMP_UNAVAILABLE
from backend.services.policy_discovery import PolicyDiscoveryError
from backend.services.policy_extraction import PolicyExtractionError
from backend.services.policy_retrieval import ERR_NO_RELEVANT_INFO
from backend.utils.browser_security import validate_agent_target_url
from backend.utils.url_validation import UrlValidationError, UrlValidator

VALID_RECOMMENDATIONS = frozenset({"Accept", "Reject", "Customize"})

OPERATION_PLANS: dict[str, tuple[str, list[str]]] = {
    "cookie_scan": (
        "Detect website cookies, classify deterministically, score risk, recommend action, and explain safely.",
        [
            "validate_request",
            "detect_cookies",
            "analyze_cookies_deterministic",
            "explain_cookies",
            "verify_cookie_scan",
            "build_cookie_response",
        ],
    ),
    "policy_discover": (
        "Discover and validate the website's probable privacy policy URL.",
        [
            "validate_request",
            "discover_policy",
            "verify_policy_discovery",
            "build_policy_discovery_response",
        ],
    ),
    "policy_analyze": (
        "Extract policy text, retrieve relevant excerpts via RAG, summarize with Groq, and verify evidence.",
        [
            "validate_request",
            "extract_policy",
            "retrieve_policy",
            "analyze_policy",
            "verify_policy_analysis",
            "build_policy_analysis_response",
        ],
    ),
}


def _record_status(state: CookieLensState, tool_name: str, status: str) -> dict[str, str]:
    updated = dict(state.get("tool_status", {}))
    updated[tool_name] = status
    return updated


def _append_item(state: CookieLensState, key: str, message: str) -> list[str]:
    items = list(state.get(key, []))
    items.append(message)
    return items


def build_nodes(
    registry: CookieLensToolRegistry,
    *,
    validator: UrlValidator | None = None,
) -> dict[str, Any]:
    """Create reusable async LangGraph nodes bound to `registry` and `validator`."""
    active_validator = validator or UrlValidator()

    async def validate_request(state: CookieLensState) -> dict[str, Any]:
        operation = state.get("operation", "")
        if operation not in VALID_OPERATIONS:
            return {
                "errors": _append_item(state, "errors", f"Unsupported operation: {operation!r}"),
                "terminated_reason": "unsupported_operation",
            }

        objective, plan = OPERATION_PLANS[operation]
        target = (
            state.get("policy_url", "")
            if operation == "policy_analyze"
            else state.get("website_url", "")
        )
        try:
            validated = validate_agent_target_url(target, active_validator)
        except UrlValidationError as exc:
            return {
                "objective": objective,
                "execution_plan": plan,
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "invalid_url",
            }

        updates: dict[str, Any] = {
            "objective": objective,
            "execution_plan": plan,
        }
        if operation == "policy_analyze":
            updates["policy_url"] = validated
        else:
            updates["website_url"] = validated
        return updates

    # ----------------------------
    # Cookie Analysis Path
    # ----------------------------

    async def detect_cookies(state: CookieLensState) -> dict[str, Any]:
        tool_name = "detect_website_cookies"
        try:
            payload = await registry.execute_tool(
                "cookie_scan",
                tool_name,
                {"url": state["website_url"]},
            )
        except (UrlValidationError, CookieScanError, ToolPermissionError) as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "cookie_detection_failed",
            }

        raw_cookies = payload.get("cookies", [])
        safe_cookies = sanitize_state_cookies(raw_cookies)
        warnings = list(state.get("warnings", []))
        if len(safe_cookies) == 0:
            warnings.append("No cookies observed during this scan.")

        return {
            "selected_tool": tool_name,
            "final_url": payload.get("finalUrl", state["website_url"]),
            "cookie_metadata": safe_cookies,
            "tool_status": _record_status(state, tool_name, "succeeded"),
            "warnings": warnings,
        }

    async def analyze_cookies_deterministic(state: CookieLensState) -> dict[str, Any]:
        cookies = state.get("cookie_metadata", [])
        final_url = state.get("final_url") or state.get("website_url", "")
        classifications: list[dict[str, Any]] = []
        risks: list[dict[str, Any]] = []
        recommendations: list[dict[str, Any]] = []
        status = dict(state.get("tool_status", {}))

        try:
            for cookie in cookies:
                cls_out = await registry.execute_tool(
                    "cookie_scan",
                    "classify_cookie",
                    {"name": cookie["name"]},
                )
                party_out = await registry.execute_tool(
                    "cookie_scan",
                    "identify_cookie_party",
                    {"url": final_url, "domain": cookie["domain"]},
                )
                category = cls_out["category"]
                party = party_out["party"]

                risk_out = await registry.execute_tool(
                    "cookie_scan",
                    "calculate_privacy_risk",
                    {
                        "category": category,
                        "party": party,
                        "secure": bool(cookie.get("secure", False)),
                        "httpOnly": bool(cookie.get("httpOnly", False)),
                        "sameSite": cookie.get("sameSite"),
                        "expires": float(cookie.get("expires", -1.0)),
                    },
                )
                rec_out = await registry.execute_tool(
                    "cookie_scan",
                    "recommend_cookie_action",
                    {
                        "category": category,
                        "riskScore": int(risk_out["riskScore"]),
                    },
                )

                classifications.append({"category": category, "party": party})
                risks.append(risk_out)
                recommendations.append(rec_out)

            for name in (
                "classify_cookie",
                "identify_cookie_party",
                "calculate_privacy_risk",
                "recommend_cookie_action",
            ):
                status[name] = "succeeded" if cookies else "skipped"
        except (ToolPermissionError, ValueError, KeyError) as exc:
            return {
                "tool_status": _record_status(state, "analyze_cookies_deterministic", "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "deterministic_analysis_failed",
            }

        return {
            "selected_tool": "recommend_cookie_action",
            "classification_results": classifications,
            "risk_results": risks,
            "recommendations": recommendations,
            "tool_status": status,
        }

    async def explain_cookies(state: CookieLensState) -> dict[str, Any]:
        tool_name = "explain_cookie_metadata"
        cookies = state.get("cookie_metadata", [])
        classifications = state.get("classification_results", [])
        if not cookies:
            return {
                "selected_tool": tool_name,
                "ai_analysis": [],
                "tool_status": _record_status(state, tool_name, "skipped"),
            }

        explanations: list[str] = []
        try:
            for cookie, cls in zip(cookies, classifications, strict=True):
                text = await registry.execute_tool(
                    "cookie_scan",
                    tool_name,
                    {
                        "name": cookie["name"],
                        "domain": cookie["domain"],
                        "category": cls["category"],
                        "party": cls["party"],
                    },
                )
                explanations.append(str(text))
        except ToolPermissionError as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "cookie_explanation_failed",
            }

        return {
            "selected_tool": tool_name,
            "ai_analysis": explanations,
            "tool_status": _record_status(state, tool_name, "succeeded"),
        }

    async def verify_cookie_scan(state: CookieLensState) -> dict[str, Any]:
        cookies = state.get("cookie_metadata", [])
        risks = state.get("risk_results", [])
        recs = state.get("recommendations", [])

        no_forbidden_keys = not state_contains_forbidden_keys(cookies)
        valid_scores = all(0 <= int(r.get("riskScore", -1)) <= 100 for r in risks)
        valid_recs = all(r.get("recommendation") in VALID_RECOMMENDATIONS for r in recs)
        passed = no_forbidden_keys and valid_scores and valid_recs

        errors = list(state.get("errors", []))
        if not passed:
            errors.append("Cookie scan verification failed.")

        return {
            "verification_results": {
                "passed": passed,
                "noForbiddenKeys": no_forbidden_keys,
                "validRiskScores": valid_scores,
                "validRecommendations": valid_recs,
            },
            "errors": errors,
        }

    async def build_cookie_response(state: CookieLensState) -> dict[str, Any]:
        cookies = state.get("cookie_metadata", [])
        classifications = state.get("classification_results", [])
        risks = state.get("risk_results", [])
        recs = state.get("recommendations", [])
        explanations = state.get("ai_analysis") or []

        response_items: list[dict[str, Any]] = []
        for cookie, cls, risk, rec, explanation in zip(
            cookies, classifications, risks, recs, explanations, strict=True
        ):
            response_items.append(
                {
                    "name": cookie["name"],
                    "domain": cookie["domain"],
                    "path": cookie["path"],
                    "expires": cookie["expires"],
                    "secure": cookie["secure"],
                    "httpOnly": cookie["httpOnly"],
                    "sameSite": cookie["sameSite"],
                    "category": cls["category"],
                    "party": cls["party"],
                    "aiExplanation": explanation,
                    "riskScore": risk["riskScore"],
                    "riskLevel": risk["riskLevel"],
                    "recommendation": rec["recommendation"],
                    "recommendationReason": rec["recommendationReason"],
                }
            )

        return {
            "final_response": response_items,
            "terminated_reason": "completed",
        }

    # ----------------------------
    # Policy Discovery Path
    # ----------------------------

    async def discover_policy(state: CookieLensState) -> dict[str, Any]:
        tool_name = "discover_privacy_policy"
        try:
            payload = await registry.execute_tool(
                "policy_discover",
                tool_name,
                {"url": state["website_url"]},
            )
        except (UrlValidationError, PolicyDiscoveryError, ToolPermissionError) as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "policy_discovery_failed",
            }

        return {
            "selected_tool": tool_name,
            "policy_url": payload["policyUrl"],
            "final_url": payload.get("finalUrl", state["website_url"]),
            "tool_status": _record_status(state, tool_name, "succeeded"),
        }

    async def verify_policy_discovery(state: CookieLensState) -> dict[str, Any]:
        discovered = state.get("policy_url", "")
        try:
            active_validator.validate(discovered)
            return {"verification_results": {"passed": True, "policyUrlValid": True}}
        except UrlValidationError as exc:
            return {
                "verification_results": {"passed": False, "policyUrlValid": False},
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "policy_verification_failed",
            }

    async def build_policy_discovery_response(state: CookieLensState) -> dict[str, Any]:
        return {
            "final_response": {"policyUrl": state["policy_url"]},
            "terminated_reason": "completed",
        }

    # ----------------------------
    # Policy Analysis Path
    # ----------------------------

    async def extract_policy(state: CookieLensState) -> dict[str, Any]:
        tool_name = "extract_privacy_policy_text"
        try:
            payload = await registry.execute_tool(
                "policy_analyze",
                tool_name,
                {"url": state["policy_url"]},
            )
        except (UrlValidationError, PolicyExtractionError, ToolPermissionError) as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "policy_extraction_failed",
            }

        return {
            "selected_tool": tool_name,
            "policy_text": payload["text"],
            "policy_total_characters": payload["totalCharacters"],
            "final_url": payload.get("finalUrl", state["policy_url"]),
            "tool_status": _record_status(state, tool_name, "succeeded"),
        }

    async def retrieve_policy(state: CookieLensState) -> dict[str, Any]:
        tool_name = "retrieve_policy_excerpts"
        try:
            payload = await registry.execute_tool(
                "policy_analyze",
                tool_name,
                {"text": state.get("policy_text", "")},
            )
        except ToolPermissionError as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "policy_retrieval_failed",
            }

        evidence = payload.get("evidence", [])
        if not evidence:
            return {
                "selected_tool": tool_name,
                "policy_evidence": [],
                "policy_context": "",
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", ERR_NO_RELEVANT_INFO),
                "terminated_reason": "insufficient_evidence",
            }

        return {
            "selected_tool": tool_name,
            "policy_evidence": evidence,
            "policy_context": payload.get("context", ""),
            "tool_status": _record_status(state, tool_name, "succeeded"),
        }

    async def analyze_policy(state: CookieLensState) -> dict[str, Any]:
        tool_name = "analyze_policy_excerpts"
        try:
            summary = await registry.execute_tool(
                "policy_analyze",
                tool_name,
                {"context": state.get("policy_context", "")},
            )
        except ToolPermissionError as exc:
            return {
                "selected_tool": tool_name,
                "tool_status": _record_status(state, tool_name, "failed"),
                "errors": _append_item(state, "errors", str(exc)),
                "terminated_reason": "policy_analysis_failed",
            }

        retries = state.get("retry_count", 0)
        is_transient = str(summary) == MSG_POLICY_TEMP_UNAVAILABLE
        updates: dict[str, Any] = {
            "selected_tool": tool_name,
            "ai_analysis": str(summary),
            "tool_status": _record_status(
                state,
                tool_name,
                "failed" if is_transient else "succeeded",
            ),
        }
        if is_transient:
            updates["retry_count"] = retries + 1
            updates["warnings"] = _append_item(
                state,
                "warnings",
                "Temporary Groq failure during policy analysis.",
            )
        return updates

    async def verify_policy_analysis(state: CookieLensState) -> dict[str, Any]:
        evidence = state.get("policy_evidence", [])
        summary = state.get("ai_analysis")
        passed = bool(evidence) and isinstance(summary, str) and bool(summary.strip())
        is_transient = str(summary) == MSG_POLICY_TEMP_UNAVAILABLE
        return {
            "verification_results": {
                "passed": passed and not is_transient,
                "hasEvidence": bool(evidence),
                "hasSummary": isinstance(summary, str) and bool(summary.strip()),
                "transientFailure": is_transient,
            }
        }

    async def build_policy_analysis_response(state: CookieLensState) -> dict[str, Any]:
        evidence = state.get("policy_evidence", [])
        return {
            "final_response": {
                "policyUrl": state["policy_url"],
                "totalCharacters": state.get("policy_total_characters", 0),
                "retrievedChunks": len(evidence),
                "analysis": state.get("ai_analysis", ""),
                "evidence": evidence,
            },
            "terminated_reason": "completed",
        }

    # ----------------------------
    # Shared Error Termination
    # ----------------------------

    async def finalize_error(state: CookieLensState) -> dict[str, Any]:
        errors = state.get("errors", [])
        detail = errors[-1] if errors else "Workflow failed."
        return {
            "final_response": {"detail": detail},
            "terminated_reason": state.get("terminated_reason") or "error",
        }

    return {
        "validate_request": validate_request,
        "detect_cookies": detect_cookies,
        "analyze_cookies_deterministic": analyze_cookies_deterministic,
        "explain_cookies": explain_cookies,
        "verify_cookie_scan": verify_cookie_scan,
        "build_cookie_response": build_cookie_response,
        "discover_policy": discover_policy,
        "verify_policy_discovery": verify_policy_discovery,
        "build_policy_discovery_response": build_policy_discovery_response,
        "extract_policy": extract_policy,
        "retrieve_policy": retrieve_policy,
        "analyze_policy": analyze_policy,
        "verify_policy_analysis": verify_policy_analysis,
        "build_policy_analysis_response": build_policy_analysis_response,
        "finalize_error": finalize_error,
    }


def route_after_validation(state: CookieLensState) -> str:
    """Conditional edge dispatching each operation to its isolated graph path."""
    if state.get("errors"):
        return "finalize_error"
    operation = state.get("operation", "")
    if operation == "cookie_scan":
        return "detect_cookies"
    if operation == "policy_discover":
        return "discover_policy"
    if operation == "policy_analyze":
        return "extract_policy"
    return "finalize_error"


def route_if_no_errors(next_node: str):
    """Build a conditional router advancing to `next_node` or terminating on error."""

    def _router(state: CookieLensState) -> str:
        return "finalize_error" if state.get("errors") else next_node

    return _router


def route_after_policy_verification(state: CookieLensState) -> str:
    """Bounded conditional retry edge after policy analysis verification."""
    if state.get("errors"):
        return "finalize_error"
    verification = state.get("verification_results", {})
    if (
        verification.get("transientFailure")
        and state.get("retry_count", 0) <= state.get("max_retries", 0)
    ):
        return "analyze_policy"
    return "build_policy_analysis_response"
