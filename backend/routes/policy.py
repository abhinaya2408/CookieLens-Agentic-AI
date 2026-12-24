"""Privacy policy API routes mirroring `com.cookielens.controller.PolicyController`."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.services.policy_discovery import PolicyDiscoveryError, PolicyDiscoveryService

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
