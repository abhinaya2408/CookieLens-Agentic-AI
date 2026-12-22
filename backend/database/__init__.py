"""Database package exposing SQLAlchemy models, sessions, and repositories."""

from backend.database.base import Base
from backend.database.models import ScanHistory
from backend.database.repository import ScanHistoryRepository, count_risk_levels
from backend.database.session import (
    DatabaseConnectionError,
    check_database_connection,
    create_db_engine,
    create_session_factory,
    ensure_schema,
    get_db,
    transaction,
)

__all__ = [
    "Base",
    "DatabaseConnectionError",
    "ScanHistory",
    "ScanHistoryRepository",
    "check_database_connection",
    "count_risk_levels",
    "create_db_engine",
    "create_session_factory",
    "ensure_schema",
    "get_db",
    "transaction",
]
