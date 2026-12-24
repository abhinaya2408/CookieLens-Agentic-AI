"""Scan history service mirroring `com.cookielens.service.ScanHistoryService`.

Uses parameterized SQLAlchemy ORM operations exclusively (never arbitrary SQL,
never invoked by any LLM). Preserves exact origin-only URL normalization from
`CookieController.java` (`scheme://host[:port]`) and duplicate prevention via
`uk_website_url` with savepoint recovery for concurrent inserts.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy.orm import Session

from backend.database.models import ScanHistory
from backend.database.repository import ScanHistoryRepository, count_risk_levels
from backend.database.session import transaction
from backend.utils.url_validation import extract_origin


class ScanHistoryService:
    """Deterministic CRUD and upsert service for `scan_history`."""

    def save_history(
        self,
        db: Session,
        url: str,
        cookies: Iterable[Any],
    ) -> ScanHistory:
        """Normalize URL to origin, count risk levels, and upsert inside a transaction."""
        cookie_list = list(cookies)
        origin = extract_origin(url)
        low, medium, high = count_risk_levels(cookie_list)
        repo = ScanHistoryRepository(db)
        with transaction(db):
            return repo.upsert_scan(
                website_url=origin,
                total_cookies=len(cookie_list),
                low_risk_cookies=low,
                medium_risk_cookies=medium,
                high_risk_cookies=high,
            )

    def get_history(self, db: Session) -> list[dict[str, Any]]:
        """Return all persisted scan history rows in Spring Boot camelCase JSON shape."""
        repo = ScanHistoryRepository(db)
        return [record.to_api_dict() for record in repo.find_all()]

    def delete_history(self, db: Session, record_id: int) -> bool:
        """Delete a record by ID inside a transaction; returns True if a row existed."""
        repo = ScanHistoryRepository(db)
        with transaction(db):
            return repo.delete_by_id(record_id)
