"""FastAPI application entry point for CookieLens Agentic AI."""

from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from typing import AsyncIterator

from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine

from backend.config import Settings, get_settings
from backend.database.session import (
    DatabaseConnectionError,
    create_db_engine,
    create_session_factory,
)
from backend.routes.cookies import router as cookies_router
from backend.routes.health import router as health_router
from backend.routes.history import router as history_router
from backend.routes.policy import router as policy_router
from backend.utils.url_validation import UrlValidationError

logger = logging.getLogger("cookielens")


def configure_logging(log_level: str) -> None:
    """Configure application logging without exposing sensitive values."""
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    logger.setLevel(getattr(logging, log_level, logging.INFO))


def create_app(
    settings: Settings | None = None,
    *,
    db_engine: Engine | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine = db_engine if db_engine is not None else create_db_engine(app_settings)
        owns_engine = db_engine is None
        application.state.settings = app_settings
        application.state.db_engine = engine
        application.state.session_factory = create_session_factory(engine)
        application.state.started = True
        logger.info("Starting %s (%s)", app_settings.app_name, app_settings.safe_summary())
        try:
            yield
        finally:
            application.state.started = False
            if owns_engine:
                engine.dispose()
            logger.info("Shutting down %s", app_settings.app_name)

    application = FastAPI(
        title="CookieLens Agentic AI",
        description="AI-Powered Cookie Intelligence and Privacy Assistant",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Strict CORS: only local frontend/backend origins and valid Chrome extension IDs.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_origin_regex=app_settings.cors_origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )

    @application.exception_handler(UrlValidationError)
    async def url_validation_exception_handler(
        _request: Request,
        exc: UrlValidationError,
    ) -> JSONResponse:
        logger.warning("Rejected invalid/unsafe URL: %s", exc)
        return JSONResponse(
            status_code=400,
            content={"detail": str(exc)},
        )

    @application.exception_handler(DatabaseConnectionError)
    async def database_exception_handler(
        _request: Request,
        exc: DatabaseConnectionError,
    ) -> JSONResponse:
        logger.error("Database connection error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"detail": "Database connection unavailable"},
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled server error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    application.include_router(health_router)
    application.include_router(cookies_router)
    application.include_router(history_router)
    application.include_router(policy_router)

    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    js_dir = frontend_dir / "js"
    if js_dir.is_dir():
        application.mount("/js", StaticFiles(directory=str(js_dir)), name="frontend-js")

    if (frontend_dir / "index.html").is_file():

        @application.get("/", include_in_schema=False)
        async def serve_index() -> FileResponse:
            return FileResponse(frontend_dir / "index.html")

    if (frontend_dir / "styles.css").is_file():

        @application.get("/styles.css", include_in_schema=False)
        async def serve_styles() -> FileResponse:
            return FileResponse(frontend_dir / "styles.css", media_type="text/css")

    if (frontend_dir / "favicon.svg").is_file():

        @application.get("/favicon.svg", include_in_schema=False)
        async def serve_favicon() -> FileResponse:
            return FileResponse(frontend_dir / "favicon.svg", media_type="image/svg+xml")

    return application


app = create_app()


if __name__ == "__main__":
    runtime_settings = get_settings()
    uvicorn.run(
        "backend.main:app",
        host=runtime_settings.app_host,
        port=runtime_settings.app_port,
        reload=runtime_settings.app_env == "development" and sys.platform != "win32",
    )
