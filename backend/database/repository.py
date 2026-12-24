"""Repository layer mirroring `com.cookielens.repository.ScanHistoryRepository`."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database.models import ScanHistory


def count_risk_levels(cookies: Iterable[Any]) -> tuple[int, int, int]:
    """Count `(low, medium, high)` cookies from dicts or objects with `risk_level`/`riskLevel`."""
    low = 0
    medium = 0
    high = 0

    for cookie in cookies:
        if isinstance(cookie, dict):
            level = cookie.get("riskLevel", cookie.get("risk_level"))
        else:
            level = getattr(cookie, "risk_level", getattr(cookie, "riskLevel", None))

        if level == "Low":
            low += 1
        elif level == "Medium":
            medium += 1
        elif level == "High":
            high += 1

    return low, medium, high


class ScanHistoryRepository:
    """Data-access helper for `scan_history` records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_website_url(self, website_url: str) -> ScanHistory | None:
        """Return the scan history record matching an exact website origin URL."""
        statement = select(ScanHistory).where(ScanHistory.website_url == website_url)
        return self._session.execute(statement).scalar_one_or_none()

    def find_by_id(self, record_id: int) -> ScanHistory | None:
        """Return a scan history record by primary key ID, or None if missing."""
        return self._session.get(ScanHistory, record_id)

    def find_all(self) -> list[ScanHistory]:
        """Return all persisted scan history records."""
        statement = select(ScanHistory)
        return list(self._session.execute(statement).scalars().all())

    def save(self, record: ScanHistory) -> ScanHistory:
        """Add (if transient) and flush a `ScanHistory` instance within the current transaction."""
        self._session.add(record)
        self._session.flush()
        self._session.refresh(record)
        return record

    def upsert_scan(
        self,
        website_url: str,
        total_cookies: int,
        low_risk_cookies: int,
        medium_risk_cookies: int,
        high_risk_cookies: int,
    ) -> ScanHistory:
        """Insert a new scan history record or update the existing one for `website_url`.

        Uses a savepoint (`begin_nested()`) so concurrent duplicate inserts violating
        `uk_website_url` recover cleanly by re-reading and updating the existing row.
        """
        existing = self.find_by_website_url(website_url)
        if existing is not None:
            existing.update_scan(
                total_cookies=total_cookies,
                low_risk_cookies=low_risk_cookies,
                medium_risk_cookies=medium_risk_cookies,
                high_risk_cookies=high_risk_cookies,
            )
            self._session.flush()
            self._session.refresh(existing)
            return existing

        record = ScanHistory(
            website_url=website_url,
            total_cookies=total_cookies,
            low_risk_cookies=low_risk_cookies,
            medium_risk_cookies=medium_risk_cookies,
            high_risk_cookies=high_risk_cookies,
        )
        try:
            with self._session.begin_nested():
                self._session.add(record)
                self._session.flush()
            self._session.refresh(record)
            return record
        except IntegrityError:
            # Concurrent transaction inserted the same website_url first; update it.
            existing = self.find_by_website_url(website_url)
            if existing is None:
                raise
            existing.update_scan(
                total_cookies=total_cookies,
                low_risk_cookies=low_risk_cookies,
                medium_risk_cookies=medium_risk_cookies,
                high_risk_cookies=high_risk_cookies,
            )
            self._session.flush()
            self._session.refresh(existing)
            return existing

    def delete_by_id(self, record_id: int) -> bool:
        """Delete a scan history record by ID; returns True if deleted, False if not found."""
        record = self.find_by_id(record_id)
        if record is None:
            return False
        self._session.delete(record)
        self._session.flush()
        return True
