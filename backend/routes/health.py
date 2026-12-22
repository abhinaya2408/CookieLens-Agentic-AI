"""Connectivity health check route preserving original CookieLens parity."""

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/hello", response_class=PlainTextResponse)
async def hello() -> str:
    """Return the exact plain-text greeting from the original Spring Boot API."""
    return "Welcome to CookieLens!"
