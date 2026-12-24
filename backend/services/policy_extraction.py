"""Privacy policy visible text extraction matching `PolicyExtractionService.java`.

Features:
- Pre-validates policy URL before launching Chromium.
- Uses an isolated, hardened Chromium context (`service_workers="block"`,
  `accept_downloads=False`, request guard, redirect watcher, timeouts, cleanup).
- Waits `3000ms` (matching original Java) for JavaScript-rendered content to load.
- Re-validates final navigated URL after redirects/load.
- Extracts visible page text via `body.inner_text()`.
- Validates non-empty content and computes `total_characters = len(text)`.
- Treats all extracted text strictly as untrusted data and NEVER logs policy text.
- Does NOT bypass authentication, access restrictions, or CAPTCHAs.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.utils.browser_security import (
    BrowserSecurityPolicy,
    run_with_windows_proactor,
    safe_browser_page,
    validate_agent_target_url,
)
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.policy_extraction")

DEFAULT_EXTRACTION_WAIT_MS = 3000
MAX_EXTRACTED_CHARACTERS = 500_000
ERR_POLICY_TEXT_NOT_FOUND = "Privacy policy text not found"
ERR_UNABLE_TO_EXTRACT = "Unable to extract privacy policy"


class PolicyExtractionError(ValueError):
    """Raised when policy text is empty or extraction fails safely.

    Subclasses `ValueError` (analogous to Java `IllegalArgumentException`) so
    API handlers can map failures to HTTP 400 with safe, original-parity messages.
    """


class PolicyExtractionResult(BaseModel):
    """Typed extraction output marking extracted content explicitly as untrusted data."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    requested_url: str
    final_url: str
    text: str
    total_characters: int = Field(..., ge=0, alias="totalCharacters")
    truncated: bool = False
    untrusted_data: bool = True

    def to_metadata_dict(self) -> dict[str, Any]:
        """Return safe observability metadata without exposing raw policy content."""
        return {
            "requestedUrl": self.requested_url,
            "finalUrl": self.final_url,
            "totalCharacters": self.total_characters,
            "truncated": self.truncated,
            "untrustedData": self.untrusted_data,
        }


def _normalize_extracted_text(
    raw_text: Any,
    *,
    max_characters: int = MAX_EXTRACTED_CHARACTERS,
) -> tuple[str, bool]:
    """Validate non-blank extracted text, remove null bytes, and apply safety cap."""
    if not isinstance(raw_text, str):
        raise PolicyExtractionError(ERR_POLICY_TEXT_NOT_FOUND)

    cleaned = raw_text.replace("\x00", "")
    if not cleaned.strip():
        raise PolicyExtractionError(ERR_POLICY_TEXT_NOT_FOUND)

    truncated = len(cleaned) > max_characters
    if truncated:
        cleaned = cleaned[:max_characters]

    return cleaned, truncated


class PolicyExtractionService:
    """Extracts visible privacy policy text inside a hardened Playwright Chromium page."""

    def __init__(
        self,
        *,
        validator: UrlValidator | None = None,
        policy: BrowserSecurityPolicy | None = None,
        wait_ms: int = DEFAULT_EXTRACTION_WAIT_MS,
        max_characters: int = MAX_EXTRACTED_CHARACTERS,
        playwright_starter: Callable[[], Awaitable[Any]] | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._validator = validator
        self._policy = policy
        self._wait_ms = max(0, wait_ms)
        self._max_characters = max(1, max_characters)
        self._playwright_starter = playwright_starter
        self._semaphore = semaphore

    async def _extract_impl(
        self,
        validated_url: str,
        active_validator: UrlValidator,
    ) -> PolicyExtractionResult:
        async with safe_browser_page(
            validated_url,
            validator=active_validator,
            policy=self._policy,
            wait_ms=self._wait_ms,
            playwright_starter=self._playwright_starter,
            semaphore=self._semaphore,
        ) as session:
            raw_text = await session.page.locator("body").inner_text()
            text, truncated = _normalize_extracted_text(
                raw_text,
                max_characters=self._max_characters,
            )
            total_characters = len(text)

            # Log character count only — never log raw extracted policy text.
            logger.info(
                "Policy characters extracted: %d (truncated=%s)",
                total_characters,
                truncated,
            )

            return PolicyExtractionResult(
                requested_url=validated_url,
                final_url=session.final_url,
                text=text,
                totalCharacters=total_characters,
                truncated=truncated,
                untrusted_data=True,
            )

    async def extract_policy_details(self, url: str) -> PolicyExtractionResult:
        """Navigate safely to `url`, extract visible body text, and report char count."""
        active_validator = self._validator or UrlValidator()
        validated_url = validate_agent_target_url(url, active_validator)

        try:
            if self._playwright_starter is None:
                return await run_with_windows_proactor(
                    lambda: self._extract_impl(validated_url, active_validator)
                )
            return await self._extract_impl(validated_url, active_validator)
        except (UrlValidationError, PolicyExtractionError):
            raise
        except Exception as exc:
            logger.error("Policy extraction error: %s", type(exc).__name__)
            raise PolicyExtractionError(ERR_UNABLE_TO_EXTRACT) from exc

    async def extract_policy(self, url: str) -> str:
        """Return only the extracted visible policy text string."""
        result = await self.extract_policy_details(url)
        return result.text


async def extract_policy(
    url: str,
    *,
    validator: UrlValidator | None = None,
    policy: BrowserSecurityPolicy | None = None,
    wait_ms: int = DEFAULT_EXTRACTION_WAIT_MS,
    max_characters: int = MAX_EXTRACTED_CHARACTERS,
    playwright_starter: Callable[[], Awaitable[Any]] | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> str:
    """Convenience wrapper returning extracted visible privacy policy text."""
    service = PolicyExtractionService(
        validator=validator,
        policy=policy,
        wait_ms=wait_ms,
        max_characters=max_characters,
        playwright_starter=playwright_starter,
        semaphore=semaphore,
    )
    return await service.extract_policy(url)
