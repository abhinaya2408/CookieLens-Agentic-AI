"""FastAPI route package for CookieLens."""

from backend.routes.health import router as health_router
from backend.routes.policy import router as policy_router

__all__ = ["health_router", "policy_router"]
