"""Playwright Python cookie detection equivalent to `CookieService.java`.

Extracts ONLY cookie metadata (`name`, `domain`, `path`, `expires`, `secure`,
`httpOnly`, `sameSite`). Actual cookie values are discarded immediately upon
extraction and are never returned, logged, persisted, or sent to any LLM.

Does NOT bypass consent banners, CAPTCHAs, or website access restrictions.
Does NOT perform classification, party identification, or risk scoring (later features).
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.utils.browser_security import (
    BrowserSecurityPolicy,
    run_with_windows_proactor,
    safe_browser_page,
    validate_agent_target_url,
)
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.cookie_detector")

DEFAULT_POST_LOAD_WAIT_MS = 2000
SESSION_COOKIE_EXPIRES = -1.0
ERR_UNABLE_TO_SCAN = "Unable to scan the website"


class CookieScanError(RuntimeError):
    """Raised when Playwright fails or times out while scanning a website."""


class RawCookieMetadata(BaseModel):
    """Sanitized cookie metadata preserving exact original CookieDetails field names.

    `extra="forbid"` guarantees a cookie `value` can never be attached accidentally.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str
    domain: str
    path: str = "/"
    expires: float = SESSION_COOKIE_EXPIRES
    secure: bool = False
    http_only: bool = Field(default=False, alias="httpOnly")
    same_site: str = Field(default="null", alias="sameSite")

    def to_api_dict(self) -> dict[str, Any]:
        """Return camelCase metadata dict matching original CookieDetails JSON keys."""
        return {
            "name": self.name,
            "domain": self.domain,
            "path": self.path,
            "expires": self.expires,
            "secure": self.secure,
            "httpOnly": self.http_only,
            "sameSite": self.same_site,
        }


class CookieScanResult(BaseModel):
    """Output of a Playwright cookie detection scan (values strictly excluded)."""

    requested_url: str
    final_url: str
    cookies: list[RawCookieMetadata] = Field(default_factory=list)
    allowed_requests: int = 0
    blocked_requests: int = 0
    redirect_checks: int = 0


def _normalize_expires(raw_expires: Any) -> float:
    """Preserve session cookies as `-1.0` matching Playwright Java/Python semantics."""
    if raw_expires is None:
        return SESSION_COOKIE_EXPIRES
    try:
        value = float(raw_expires)
    except (TypeError, ValueError):
        return SESSION_COOKIE_EXPIRES
    if not math.isfinite(value) or value < 0:
        return SESSION_COOKIE_EXPIRES
    return value


def _normalize_same_site(raw_same_site: Any) -> str:
    """Match Java `String.valueOf(cookie.sameSite)` (`STRICT`, `LAX`, `NONE`, or `null`)."""
    if raw_same_site is None:
        return "null"
    normalized = str(raw_same_site).strip().upper()
    return normalized if normalized else "null"


def sanitize_raw_cookie(raw_cookie: Mapping[str, Any]) -> RawCookieMetadata:
    """Convert a raw Playwright cookie mapping into metadata with `value` stripped."""
    # Never read or retain `value`; construct strictly from the 7 allowlisted fields.
    raw_name = raw_cookie.get("name")
    raw_domain = raw_cookie.get("domain")
    raw_path = raw_cookie.get("path")
    return RawCookieMetadata(
        name="" if raw_name is None else str(raw_name),
        domain="" if raw_domain is None else str(raw_domain),
        path="/" if raw_path is None or str(raw_path) == "" else str(raw_path),
        expires=_normalize_expires(raw_cookie.get("expires")),
        secure=bool(raw_cookie.get("secure", False)),
        httpOnly=bool(raw_cookie.get("httpOnly", False)),
        sameSite=_normalize_same_site(raw_cookie.get("sameSite")),
    )


class CookieDetector:
    """Detects website cookies inside a fresh, isolated, security-hardened Chromium context."""

    def __init__(
        self,
        *,
        validator: UrlValidator | None = None,
        policy: BrowserSecurityPolicy | None = None,
        wait_ms: int = DEFAULT_POST_LOAD_WAIT_MS,
        playwright_starter: Callable[[], Awaitable[Any]] | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._validator = validator
        self._policy = policy
        self._wait_ms = max(0, wait_ms)
        self._playwright_starter = playwright_starter
        self._semaphore = semaphore

    async def _scan_cookies_impl(self, validated_url: str) -> CookieScanResult:
        async with safe_browser_page(
            validated_url,
            validator=self._validator,
            policy=self._policy,
            wait_ms=self._wait_ms,
            playwright_starter=self._playwright_starter,
            semaphore=self._semaphore,
        ) as session:
            raw_cookies = await session.context.cookies()
            sanitized_cookies: list[RawCookieMetadata] = []

            for raw_cookie in raw_cookies or []:
                # Immediately discard actual cookie value in-place before further handling.
                if isinstance(raw_cookie, dict):
                    raw_cookie.pop("value", None)
                sanitized_cookies.append(sanitize_raw_cookie(raw_cookie))

            logger.info(
                "Cookie scan completed: count=%d allowed_requests=%d blocked_requests=%d",
                len(sanitized_cookies),
                session.stats.allowed_requests,
                session.stats.blocked_requests,
            )

            return CookieScanResult(
                requested_url=validated_url,
                final_url=session.final_url,
                cookies=sanitized_cookies,
                allowed_requests=session.stats.allowed_requests,
                blocked_requests=session.stats.blocked_requests,
                redirect_checks=session.stats.redirect_checks,
            )

    async def scan_cookies(self, url: str) -> CookieScanResult:
        """Navigate to `url` safely and extract sanitized cookie metadata only."""
        validated_url = validate_agent_target_url(url, self._validator)

        try:
            if self._playwright_starter is None:
                return await run_with_windows_proactor(
                    lambda: self._scan_cookies_impl(validated_url)
                )
            return await self._scan_cookies_impl(validated_url)
        except UrlValidationError:
            raise
        except Exception as exc:
            logger.error("Cookie scan failed: %s", type(exc).__name__)
            raise CookieScanError(ERR_UNABLE_TO_SCAN) from exc


async def detect_cookies(
    url: str,
    *,
    validator: UrlValidator | None = None,
    policy: BrowserSecurityPolicy | None = None,
    wait_ms: int = DEFAULT_POST_LOAD_WAIT_MS,
    playwright_starter: Callable[[], Awaitable[Any]] | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> CookieScanResult:
    """Convenience wrapper running `CookieDetector.scan_cookies`."""
    detector = CookieDetector(
        validator=validator,
        policy=policy,
        wait_ms=wait_ms,
        playwright_starter=playwright_starter,
        semaphore=semaphore,
    )
    return await detector.scan_cookies(url)
