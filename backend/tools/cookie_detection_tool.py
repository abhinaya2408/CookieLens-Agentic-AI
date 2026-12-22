"""Reusable typed cookie detection tool ready for LangGraph agent integration."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.services.cookie_detector import CookieDetector, RawCookieMetadata


class CookieDetectionInput(BaseModel):
    """Input schema for the cookie detection tool."""

    url: str = Field(..., description="Public HTTP or HTTPS website URL to scan for cookies.")


class CookieDetectionOutput(BaseModel):
    """Typed tool output containing only sanitized cookie metadata (no cookie values)."""

    requested_url: str
    final_url: str
    cookie_count: int
    cookies: list[RawCookieMetadata] = Field(default_factory=list)
    allowed_requests: int = 0
    blocked_requests: int = 0
    redirect_checks: int = 0

    def to_payload(self) -> dict[str, Any]:
        """Serialize cookies with exact camelCase keys for downstream API/agent nodes."""
        return {
            "requestedUrl": self.requested_url,
            "finalUrl": self.final_url,
            "cookieCount": self.cookie_count,
            "cookies": [cookie.to_api_dict() for cookie in self.cookies],
            "allowedRequests": self.allowed_requests,
            "blockedRequests": self.blocked_requests,
            "redirectChecks": self.redirect_checks,
        }


async def run_cookie_detection_tool(
    url: str,
    *,
    detector: CookieDetector | None = None,
) -> CookieDetectionOutput:
    """Execute Playwright cookie detection with URL validation and value stripping."""
    active_detector = detector or CookieDetector()
    result = await active_detector.scan_cookies(url)
    return CookieDetectionOutput(
        requested_url=result.requested_url,
        final_url=result.final_url,
        cookie_count=len(result.cookies),
        cookies=result.cookies,
        allowed_requests=result.allowed_requests,
        blocked_requests=result.blocked_requests,
        redirect_checks=result.redirect_checks,
    )


def build_cookie_detection_tool(detector: CookieDetector | None = None) -> Any:
    """Create a LangChain/LangGraph `StructuredTool` wrapping `run_cookie_detection_tool`."""
    from langchain_core.tools import StructuredTool

    active_detector = detector or CookieDetector()

    async def _invoke(url: str) -> dict[str, Any]:
        output = await run_cookie_detection_tool(url, detector=active_detector)
        return output.to_payload()

    return StructuredTool.from_function(
        coroutine=_invoke,
        name="detect_website_cookies",
        description=(
            "Safely visits a public HTTP or HTTPS website in an isolated headless Chromium "
            "context and returns cookie metadata (name, domain, path, expires, secure, "
            "httpOnly, sameSite) plus the final URL. Cookie values are never returned."
        ),
        args_schema=CookieDetectionInput,
    )
