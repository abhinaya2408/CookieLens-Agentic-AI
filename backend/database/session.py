"""SQLAlchemy engine, connection pooling, session, and transaction management."""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.config import Settings, get_settings
from backend.database.base import Base

logger = logging.getLogger("cookielens.database")


class DatabaseConnectionError(RuntimeError):
    """Raised when the database cannot be reached or fails safely without leaking secrets."""


def create_db_engine(
    settings: Settings | None = None,
    *,
    database_url: str | None = None,
    echo: bool | None = None,
) -> Engine:
    """Create a configured SQLAlchemy engine with connection pooling.

    Does not open a physical connection until first use (`pool_pre_ping=True`
    validates connections when checked out).
    """
    cfg = settings or get_settings()
    target_url = database_url if database_url is not None else cfg.database_url
    sql_echo = cfg.db_echo if echo is None else echo

    engine_kwargs: dict[str, Any] = {
        "echo": sql_echo,
        "pool_pre_ping": True,
        "future": True,
    }

    if target_url.startswith("mysql"):
        engine_kwargs.update(
            {
                "pool_size": cfg.db_pool_size,
                "max_overflow": cfg.db_max_overflow,
                "pool_timeout": cfg.db_pool_timeout,
                "pool_recycle": cfg.db_pool_recycle,
                "connect_args": {
                    "connect_timeout": cfg.db_connect_timeout,
                    "charset": "utf8mb4",
                },
            }
        )

    return create_engine(target_url, **engine_kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy sessionmaker bound to the provided engine."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )


def ensure_schema(engine: Engine) -> None:
    """Safely create missing tables without dropping, truncating, or altering existing ones."""
    # Ensure ORM models are imported so metadata is populated.
    import backend.database.models  # noqa: F401

    try:
        Base.metadata.create_all(bind=engine, checkfirst=True)
    except SQLAlchemyError as exc:
        logger.error("Failed to verify/create database schema: %s", type(exc).__name__)
        raise DatabaseConnectionError("Unable to initialize database schema.") from exc


def check_database_connection(engine: Engine) -> tuple[bool, str]:
    """Probe database connectivity with `SELECT 1` without leaking credentials."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, "ok"
    except OperationalError as exc:
        logger.warning("Database connection check failed: %s", type(exc).__name__)
        orig = getattr(exc, "orig", None)
        code = orig.args[0] if orig and getattr(orig, "args", None) else None
        if code is not None:
            return False, f"OperationalError (code={code})"
        return False, "OperationalError"
    except SQLAlchemyError as exc:
        logger.warning("Database connectivity error: %s", type(exc).__name__)
        return False, type(exc).__name__


@contextmanager
def transaction(session: Session) -> Iterator[Session]:
    """Run operations inside an explicit transaction with automatic rollback on error."""
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a managed SQLAlchemy session per request."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state,
        "session_factory",
        None,
    )
    if session_factory is None:
        raise DatabaseConnectionError("Database session factory is not initialized.")

    try:
        session = session_factory()
    except SQLAlchemyError as exc:
        logger.error("Unable to open database session: %s", type(exc).__name__)
        raise DatabaseConnectionError("Unable to connect to the database.") from exc

    try:
        yield session
    except DatabaseConnectionError:
        session.rollback()
        raise
    except OperationalError as exc:
        session.rollback()
        logger.error("Database operational error during request: %s", type(exc).__name__)
        raise DatabaseConnectionError("Database connection error.") from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
