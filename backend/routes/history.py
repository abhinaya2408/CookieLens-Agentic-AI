"""Direct scan history CRUD routes (intentionally outside LLM/agent workflows)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from backend.database.repository import ScanHistoryRepository
from backend.database.session import get_db, transaction

router = APIRouter(prefix="/api", tags=["history"])


@router.get("/history")
def get_history(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return all scan history records in exact Spring Boot camelCase JSON format."""
    repo = ScanHistoryRepository(db)
    return [record.to_api_dict() for record in repo.find_all()]


@router.delete("/history/{record_id}", status_code=204)
def delete_history(record_id: int, db: Session = Depends(get_db)) -> Response:
    """Delete a scan history record by ID, preserving original `204 No Content` parity."""
    repo = ScanHistoryRepository(db)
    with transaction(db):
        repo.delete_by_id(record_id)
    return Response(status_code=204)
