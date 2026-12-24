"""Cookie scan API route wired to the end-to-end LangGraph multi-agent workflow."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from backend.database.repository import ScanHistoryRepository, count_risk_levels
from backend.database.session import get_db, transaction
from backend.utils.url_validation import extract_origin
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


@router.get("/scan")
async def scan_website(
    url: str = Query(..., description="Public HTTP or HTTPS website URL to scan."),
    orchestrator: AgenticOrchestrator = Depends(get_orchestrator),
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
        status_code = 504 if result.terminated_reason == "deadline_exceeded" else 400
        raise HTTPException(status_code=status_code, detail=detail)

    cookies: list[dict[str, Any]] = result.final_response or []
    origin = extract_origin(url)
    low, medium, high = count_risk_levels(cookies)
    repo = ScanHistoryRepository(db)
    with transaction(db):
        repo.upsert_scan(
            website_url=origin,
            total_cookies=len(cookies),
            low_risk_cookies=low,
            medium_risk_cookies=medium,
            high_risk_cookies=high,
        )

    return cookies
