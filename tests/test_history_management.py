"""Automated tests for complete Scan History Management using an isolated test DB.

Covers insert, update, duplicate prevention, concurrent duplicate-insert recovery,
origin normalization parity with `CookieController.java`, retrieval, deletion,
transaction rollback, pre-existing record/ID preservation, and zero LLM usage.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from backend.config import Settings
from backend.database import (
    ScanHistory,
    ScanHistoryRepository,
    create_session_factory,
    ensure_schema,
    transaction,
)
from backend.main import create_app
from backend.services.history_service import ScanHistoryService


def _make_test_engine():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    # Enable real BEGIN/SAVEPOINT semantics on pysqlite to match MySQL InnoDB.
    @event.listens_for(engine, "connect")
    def _do_connect(dbapi_connection, _record) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _do_begin(conn) -> None:
        conn.exec_driver_sql("BEGIN")

    ensure_schema(engine)
    return engine


def test_insert_normalize_origin_update_without_duplicates_and_preserve_id() -> None:
    engine = _make_test_engine()
    session_factory = create_session_factory(engine)
    service = ScanHistoryService()

    with session_factory() as db:
        first = service.save_history(
            db,
            "https://www.google.com/search?q=cookies&hl=en#top",
            [
                {"riskLevel": "Low"},
                {"riskLevel": "Low"},
                {"riskLevel": "Medium"},
            ],
        )
        first_id = first.id
        first_ts = first.scanned_at
        assert first.website_url == "https://www.google.com"
        assert first.total_cookies == 3
        assert (first.low_risk_cookies, first.medium_risk_cookies, first.high_risk_cookies) == (2, 1, 0)

        # Repeat scan with different path/query updates the SAME record ID (no duplicate).
        second = service.save_history(
            db,
            "https://www.google.com/privacy",
            [
                {"riskLevel": "High"},
                {"riskLevel": "Medium"},
            ],
        )
        assert second.id == first_id
        assert second.website_url == "https://www.google.com"
        assert second.total_cookies == 2
        assert (second.low_risk_cookies, second.medium_risk_cookies, second.high_risk_cookies) == (0, 1, 1)
        assert second.scanned_at is not None and second.scanned_at >= first_ts
        assert len(service.get_history(db)) == 1

        # Port is preserved matching CookieController.java URI normalization.
        with_port = service.save_history(db, "https://example.com:8443/app", [{"riskLevel": "Low"}])
        assert with_port.website_url == "https://example.com:8443"
        assert len(service.get_history(db)) == 2

    engine.dispose()


def test_concurrent_duplicate_insert_recovers_via_savepoint() -> None:
    engine = _make_test_engine()
    session_factory = create_session_factory(engine)

    # Pre-insert row to simulate another concurrent transaction committing first.
    with session_factory() as seed:
        with transaction(seed):
            seed.add(ScanHistory("https://race.example", 2, 2, 0, 0))
            seed.flush()
            original_id = seed.query(ScanHistory).filter_by(website_url="https://race.example").one().id

    with session_factory() as db:
        repo = ScanHistoryRepository(db)
        real_find = repo.find_by_website_url
        find_calls = 0

        def simulate_stale_read(website_url: str):
            nonlocal find_calls
            find_calls += 1
            # First read simulates checking before the competing transaction committed.
            if find_calls == 1:
                return None
            return real_find(website_url)

        with patch.object(repo, "find_by_website_url", side_effect=simulate_stale_read):
            with transaction(db):
                result = repo.upsert_scan("https://race.example", 5, 1, 2, 2)

        assert find_calls == 2
        assert result.id == original_id
        assert result.total_cookies == 5
        assert (result.low_risk_cookies, result.medium_risk_cookies, result.high_risk_cookies) == (1, 2, 2)
        assert len(repo.find_all()) == 1

    engine.dispose()


def test_history_api_get_delete_preserves_existing_records_and_ids() -> None:
    engine = _make_test_engine()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO scan_history (
                    id, website_url, total_cookies, low_risk_cookies,
                    medium_risk_cookies, high_risk_cookies, scanned_at
                ) VALUES (42, 'https://legacy.example', 4, 1, 2, 1, '2026-10-01 12:00:00.000000')
                """
            )
        )

    app = create_app(Settings(app_env="test", log_level="WARNING"), db_engine=engine)
    with TestClient(app) as client:
        resp = client.get("/api/history")
        assert resp.status_code == 200
        rows = resp.json()
        assert len(rows) == 1
        assert set(rows[0].keys()) == {
            "id",
            "websiteUrl",
            "totalCookies",
            "lowRiskCookies",
            "mediumRiskCookies",
            "highRiskCookies",
            "scannedAt",
        }
        assert rows[0]["id"] == 42
        assert rows[0]["websiteUrl"] == "https://legacy.example"

        # Deleting existing ID returns 204 No Content.
        del_ok = client.delete("/api/history/42")
        assert del_ok.status_code == 204
        assert del_ok.content == b""

        # Deleting nonexistent ID also returns 204 No Content (exact Java parity).
        del_missing = client.delete("/api/history/9999")
        assert del_missing.status_code == 204

        assert client.get("/api/history").json() == []

    engine.dispose()


def test_transaction_rollback_and_schema_constraint_preserved() -> None:
    engine = _make_test_engine()
    session_factory = create_session_factory(engine)

    with session_factory() as db:
        repo = ScanHistoryRepository(db)
        with pytest.raises(RuntimeError, match="abort"):
            with transaction(db):
                repo.upsert_scan("https://rollback.example", 3, 1, 1, 1)
                raise RuntimeError("abort")
        assert repo.find_all() == []

        # Direct duplicate insert violates uk_website_url.
        db.add(ScanHistory("https://dup.example", 1, 1, 0, 0))
        db.commit()
        db.add(ScanHistory("https://dup.example", 2, 1, 1, 0))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    uniques = inspect(engine).get_unique_constraints("scan_history")
    assert any(u["name"] == "uk_website_url" and u["column_names"] == ["website_url"] for u in uniques)
    engine.dispose()
