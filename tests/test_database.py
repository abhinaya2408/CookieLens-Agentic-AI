"""Automated tests for SQLAlchemy MySQL integration, ORM parity, and failure handling.

Uses an isolated in-memory SQLite database, MySQL DDL compilation, and mocked
connection failures so production CookieLens records are never modified.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from backend.config import Settings
from backend.database import (
    DatabaseConnectionError,
    ScanHistory,
    ScanHistoryRepository,
    check_database_connection,
    count_risk_levels,
    create_db_engine,
    create_session_factory,
    ensure_schema,
    get_db,
    transaction,
)
from backend.main import create_app


def _make_sqlite_engine():
    return create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )


def _make_mysql_settings() -> Settings:
    return Settings(
        app_env="test",
        log_level="WARNING",
        db_host="localhost",
        db_port=3306,
        db_name="cookielens",
        db_test_name="cookielens_test",
        db_username="test_user",
        db_password="super-secret-password",
        db_pool_size=7,
        db_max_overflow=13,
        db_pool_timeout=25,
        db_pool_recycle=900,
        db_connect_timeout=5,
        db_echo=False,
    )


def test_mysql_ddl_matches_original_hibernate_schema() -> None:
    ddl = str(CreateTable(ScanHistory.__table__).compile(dialect=mysql.dialect()))
    normalized = " ".join(ddl.split())

    assert "CREATE TABLE scan_history" in normalized
    assert "id BIGINT NOT NULL AUTO_INCREMENT" in normalized
    assert "website_url VARCHAR(255) NOT NULL" in normalized
    assert "total_cookies INTEGER NOT NULL" in normalized
    assert "low_risk_cookies INTEGER NOT NULL" in normalized
    assert "medium_risk_cookies INTEGER NOT NULL" in normalized
    assert "high_risk_cookies INTEGER NOT NULL" in normalized
    assert "scanned_at DATETIME(6)" in normalized
    assert "PRIMARY KEY (id)" in normalized
    assert "CONSTRAINT uk_website_url UNIQUE (website_url)" in normalized


def test_mysql_engine_pooling_configuration() -> None:
    settings = _make_mysql_settings()
    engine = create_db_engine(settings)
    try:
        assert engine.pool.size() == 7
        assert engine.pool._max_overflow == 13
        assert engine.pool._timeout == 25
        assert engine.pool._recycle == 900
        assert engine.pool._pre_ping is True
        assert engine.dialect.driver == "pymysql"
        assert engine.url.database == "cookielens"
    finally:
        engine.dispose()


def test_existing_records_compatibility_and_camelcase_serialization() -> None:
    engine = _make_sqlite_engine()
    ensure_schema(engine)

    # Simulate an existing CookieLens row inserted by Spring Boot/Hibernate.
    existing_ts = "2026-11-15 10:20:30.123456"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO scan_history (
                    website_url,
                    total_cookies,
                    low_risk_cookies,
                    medium_risk_cookies,
                    high_risk_cookies,
                    scanned_at
                ) VALUES (:url, :total, :low, :med, :high, :ts)
                """
            ),
            {
                "url": "https://www.google.com",
                "total": 3,
                "low": 2,
                "med": 1,
                "high": 0,
                "ts": existing_ts,
            },
        )

    session_factory = create_session_factory(engine)
    with session_factory() as session:
        repo = ScanHistoryRepository(session)
        record = repo.find_by_website_url("https://www.google.com")
        assert record is not None
        assert record.id == 1
        assert record.total_cookies == 3
        assert isinstance(record.scanned_at, datetime)

        payload = record.to_api_dict()
        assert payload == {
            "id": 1,
            "websiteUrl": "https://www.google.com",
            "totalCookies": 3,
            "lowRiskCookies": 2,
            "mediumRiskCookies": 1,
            "highRiskCookies": 0,
            "scannedAt": "2026-11-15T10:20:30.123456",
        }

    engine.dispose()


def test_unique_constraint_prevents_duplicate_website_urls() -> None:
    engine = _make_sqlite_engine()
    ensure_schema(engine)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        session.add(ScanHistory("https://example.com", 2, 1, 1, 0))
        session.commit()

        session.add(ScanHistory("https://example.com", 5, 2, 2, 1))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    engine.dispose()


def test_repository_upsert_update_delete_and_ensure_schema_idempotent() -> None:
    engine = _make_sqlite_engine()
    ensure_schema(engine)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        repo = ScanHistoryRepository(session)
        with transaction(session):
            created = repo.upsert_scan("https://example.org", 4, 2, 1, 1)
            first_id = created.id
            first_ts = created.scanned_at

        # Calling ensure_schema again must not drop or alter existing records.
        ensure_schema(engine)

        with transaction(session):
            updated = repo.upsert_scan("https://example.org", 6, 1, 2, 3)

        assert updated.id == first_id
        assert updated.total_cookies == 6
        assert updated.low_risk_cookies == 1
        assert updated.medium_risk_cookies == 2
        assert updated.high_risk_cookies == 3
        assert updated.scanned_at is not None
        assert updated.scanned_at >= first_ts
        assert len(repo.find_all()) == 1

        with transaction(session):
            assert repo.delete_by_id(first_id) is True
            assert repo.delete_by_id(first_id) is False
        assert repo.find_all() == []

    # Verify table metadata reflects exact original column names.
    columns = {col["name"] for col in inspect(engine).get_columns("scan_history")}
    assert columns == {
        "id",
        "website_url",
        "total_cookies",
        "low_risk_cookies",
        "medium_risk_cookies",
        "high_risk_cookies",
        "scanned_at",
    }
    engine.dispose()


def test_transaction_rolls_back_on_exception() -> None:
    engine = _make_sqlite_engine()
    ensure_schema(engine)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        repo = ScanHistoryRepository(session)
        with pytest.raises(RuntimeError, match="boom"):
            with transaction(session):
                repo.save(ScanHistory("https://rollback.example", 2, 2, 0, 0))
                raise RuntimeError("boom")

        assert repo.find_all() == []

    engine.dispose()


def test_count_risk_levels_supports_dicts_and_objects() -> None:
    class FakeCookie:
        def __init__(self, risk_level: str) -> None:
            self.risk_level = risk_level

    cookies = [
        {"riskLevel": "Low"},
        {"riskLevel": "Medium"},
        {"risk_level": "High"},
        FakeCookie("Low"),
        {"riskLevel": "Unknown"},
    ]
    assert count_risk_levels(cookies) == (2, 1, 1)


def test_fastapi_get_db_dependency_and_connection_error_response() -> None:
    engine = _make_sqlite_engine()
    ensure_schema(engine)
    app = create_app(_make_mysql_settings(), db_engine=engine)

    @app.get("/api/_db_test")
    def db_test(db: Session = Depends(get_db)) -> dict[str, int]:
        repo = ScanHistoryRepository(db)
        with transaction(db):
            repo.upsert_scan("https://di.example", 1, 1, 0, 0)
        return {"count": len(repo.find_all())}

    @app.get("/api/_db_fail")
    def db_fail(_db: Session = Depends(get_db)) -> dict[str, str]:
        raise OperationalError("SELECT 1", {}, Exception("super-secret-password"))

    with TestClient(app) as client:
        ok_resp = client.get("/api/_db_test")
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {"count": 1}

        fail_resp = client.get("/api/_db_fail")
        assert fail_resp.status_code == 503
        assert fail_resp.json() == {"detail": "Database connection unavailable"}
        assert "super-secret-password" not in fail_resp.text

    engine.dispose()


def test_check_database_connection_sanitizes_errors() -> None:
    mock_engine = MagicMock()
    orig = Exception(1045, "Access denied for 'test_user' using super-secret-password")
    mock_engine.connect.side_effect = OperationalError("SELECT 1", {}, orig)

    ok, message = check_database_connection(mock_engine)
    assert ok is False
    assert "super-secret-password" not in message
    assert "OperationalError" in message


def test_ensure_schema_wraps_sqlalchemy_errors() -> None:
    mock_engine = MagicMock()
    with patch("backend.database.session.Base.metadata.create_all") as create_all:
        create_all.side_effect = OperationalError("CREATE TABLE", {}, Exception("db down"))
        with pytest.raises(DatabaseConnectionError, match="Unable to initialize database schema."):
            ensure_schema(mock_engine)


def test_app_lifespan_initializes_and_disposes_engine() -> None:
    app = create_app(_make_mysql_settings())

    with TestClient(app) as client:
        assert app.state.db_engine is not None
        assert app.state.session_factory is not None
        # Health endpoint must keep working even without a live MySQL connection.
        response = client.get("/api/hello")
        assert response.status_code == 200
        assert response.text == "Welcome to CookieLens!"
