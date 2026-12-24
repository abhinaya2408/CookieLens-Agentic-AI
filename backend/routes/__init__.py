"""FastAPI route package for CookieLens."""

from backend.routes.cookies import router as cookies_router
from backend.routes.health import router as health_router
from backend.routes.history import router as history_router
from backend.routes.policy import router as policy_router

__all__ = ["cookies_router", "health_router", "history_router", "policy_router"]
