"""Privacy policy API routes mirroring `com.cookielens.controller.PolicyController`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.services.policy_analysis import PolicyAnalysisError, PolicyAnalysisService
from backend.services.policy_discovery import PolicyDiscoveryError, PolicyDiscoveryService
from backend.services.policy_extraction import PolicyExtractionError

router = APIRouter(prefix="/api/policy", tags=["policy"])


def get_policy_discovery_service(request: Request) -> PolicyDiscoveryService:
    """Resolve `PolicyDiscoveryService` from app state or instantiate the default."""
    service: PolicyDiscoveryService | None = getattr(
        request.app.state,
        "policy_discovery_service",
        None,
    )
    if service is None:
        return PolicyDiscoveryService()
    return service


def get_policy_analysis_service(request: Request) -> PolicyAnalysisService:
    """Resolve `PolicyAnalysisService` from app state or instantiate the default."""
    service: PolicyAnalysisService | None = getattr(
        request.app.state,
        "policy_analysis_service",
        None,
    )
    if service is None:
        return PolicyAnalysisService()
    return service


@router.get("/discover")
async def discover_policy(
    url: str = Query(..., description="Public HTTP or HTTPS website URL."),
    service: PolicyDiscoveryService = Depends(get_policy_discovery_service),
) -> dict[str, str]:
    """Automatically detect a website's probable privacy policy URL.

    Preserves original Spring Boot response contract:
    - `200 OK`: `{"policyUrl": "https://..."}`
    - `400 Bad Request`: invalid/private URL, missing policy link, or discovery failure
    """
    try:
        policy_url = await service.discover_policy(url)
    except PolicyDiscoveryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"policyUrl": policy_url}


@router.get("/analyze")
async def analyze_policy(
    url: str = Query(..., description="Public HTTP or HTTPS privacy policy URL."),
    service: PolicyAnalysisService = Depends(get_policy_analysis_service),
) -> dict[str, Any]:
    """Analyze a privacy policy using Playwright extraction, RAG retrieval, and Groq AI.

    Preserves original Spring Boot response contract:
    - `200 OK`: `{policyUrl, totalCharacters, retrievedChunks, analysis, evidence}`
    - `400 Bad Request`: invalid/private URL, extraction failure, or no relevant excerpts
    """
    try:
        result = await service.analyze_policy(url)
    except (PolicyExtractionError, PolicyAnalysisError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return result.to_api_dict()
