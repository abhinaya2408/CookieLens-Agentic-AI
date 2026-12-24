"""Cookie scan API route wired to the end-to-end LangGraph multi-agent workflow."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from backend.database.session import get_db
from backend.services.history_service import ScanHistoryService
from backend.workflows.end_to_end_graph import AgenticOrchestrator

router = APIRouter(prefix="/api", tags=["cookies"])


def get_orchestrator(request: Request) -> AgenticOrchestrator:
    """Resolve `AgenticOrchestrator` from app state or instantiate the default."""
    orchestrator: AgenticOrchestrator | None = getattr(
        request.app.state,
        "agentic_orchestrator",
        None,
    )
    if orchestrator is None:
        return AgenticOrchestrator()
    return orchestrator


def get_history_service() -> ScanHistoryService:
    """Provide the deterministic `ScanHistoryService`."""
    return ScanHistoryService()


@router.get("/scan")
async def scan_website(
    url: str = Query(..., description="Public HTTP or HTTPS website URL to scan."),
    orchestrator: AgenticOrchestrator = Depends(get_orchestrator),
    history_service: ScanHistoryService = Depends(get_history_service),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Scan website cookies via the multi-agent LangGraph workflow and save origin summary.

    Preserves exact original Spring Boot contract:
    - `200 OK`: JSON array of 14-field `CookieDetails` objects (never cookie `value`)
    - `400 Bad Request`: invalid/private URL or scan failure
    - Persists origin-only (`scheme://host[:port]`) counts in `scan_history`
    """
    result = await orchestrator.execute("cookie_scan", website_url=url)
    if result.errors:
        detail = result.errors[-1]
        if result.terminated_reason == "deadline_exceeded":
            status_code = 504
        elif result.terminated_reason in {"workflow_error", "recursion_limit_exceeded"}:
            status_code = 500
        else:
            status_code = 400
        raise HTTPException(status_code=status_code, detail=detail)

    if not isinstance(result.final_response, list):
        raise HTTPException(
            status_code=500,
            detail="Cookie analysis did not return a valid result.",
        )

    cookies: list[dict[str, Any]] = result.final_response
    history_service.save_history(db, url, cookies)
    return cookies
