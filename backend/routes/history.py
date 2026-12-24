"""Direct scan history CRUD routes (intentionally outside LLM/agent workflows)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from backend.database.session import get_db
from backend.services.history_service import ScanHistoryService

router = APIRouter(prefix="/api", tags=["history"])


def get_history_service() -> ScanHistoryService:
    """Provide the deterministic `ScanHistoryService`."""
    return ScanHistoryService()


@router.get("/history")
def get_history(
    db: Session = Depends(get_db),
    history_service: ScanHistoryService = Depends(get_history_service),
) -> list[dict[str, Any]]:
    """Return all scan history records in exact Spring Boot camelCase JSON format."""
    return history_service.get_history(db)


@router.delete("/history/{record_id}", status_code=204)
def delete_history(
    record_id: int,
    db: Session = Depends(get_db),
    history_service: ScanHistoryService = Depends(get_history_service),
) -> Response:
    """Delete a scan history record by ID, preserving original `204 No Content` parity."""
    history_service.delete_history(db, record_id)
    return Response(status_code=204)
