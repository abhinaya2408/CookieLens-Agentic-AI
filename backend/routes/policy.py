"""Privacy policy API routes routed through the end-to-end LangGraph workflow.

Preserves exact original Spring Boot contracts and honors explicit service overrides
on `app.state` for isolated unit tests.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from backend.services.policy_analysis import PolicyAnalysisError, PolicyAnalysisService
from backend.services.policy_discovery import PolicyDiscoveryError, PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionError
from backend.workflows.end_to_end_graph import AgenticOrchestrator

router = APIRouter(prefix="/api/policy", tags=["policy"])


@router.get("/discover")
async def discover_policy(
    request: Request,
    url: str = Query(..., description="Public HTTP or HTTPS website URL."),
) -> dict[str, str]:
    """Automatically detect a website's probable privacy policy URL (`{"policyUrl": ...}`)."""
    override: PolicyDiscoveryService | None = getattr(
        request.app.state,
        "policy_discovery_service",
        None,
    )
    if override is not None:
        try:
            policy_url = await override.discover_policy(url)
        except PolicyDiscoveryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"policyUrl": policy_url}

    orchestrator: AgenticOrchestrator = getattr(
        request.app.state,
        "agentic_orchestrator",
        None,
    ) or AgenticOrchestrator()
    result = await orchestrator.execute("policy_discover", website_url=url)
    if result.errors:
        status_code = 504 if result.terminated_reason == "deadline_exceeded" else 400
        raise HTTPException(status_code=status_code, detail=result.errors[-1])
    return result.final_response


@router.get("/analyze")
async def analyze_policy(
    request: Request,
    url: str = Query(..., description="Public HTTP or HTTPS privacy policy URL."),
) -> dict[str, Any]:
    """Analyze a privacy policy using the multi-agent RAG workflow."""
    override: PolicyAnalysisService | None = getattr(
        request.app.state,
        "policy_analysis_service",
        None,
    )
    if override is not None:
        try:
            result = await override.analyze_policy(url)
        except (PolicyExtractionError, PolicyAnalysisError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.to_api_dict()

    orchestrator: AgenticOrchestrator = getattr(
        request.app.state,
        "agentic_orchestrator",
        None,
    ) or AgenticOrchestrator()
    result = await orchestrator.execute("policy_analyze", policy_url=url)
    if result.errors:
        status_code = 504 if result.terminated_reason == "deadline_exceeded" else 400
        raise HTTPException(status_code=status_code, detail=result.errors[-1])
    return result.final_response
