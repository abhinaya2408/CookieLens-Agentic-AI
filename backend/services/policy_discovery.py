"""Automatic privacy policy discovery matching `PolicyDiscoveryService.java`.

Scoring rules (exact cumulative match from original Java source):
- `innerText` (lowercased) contains `"privacy policy"`    -> +10
- `innerText` (lowercased) contains `"privacy statement"` -> +10
- `innerText` (lowercased) contains `"privacy notice"`    -> +10
- `innerText.strip()` (lowercased) equals `"privacy"`     -> +8
- `href` (lowercased) contains `"privacy"`                -> +5

Selection rules:
- Evaluates `a[href]` hyperlinks in document order starting with `best_score = 0`.
- Converts relative URLs to absolute URLs against the final navigated page URL.
- When `score > best_score` (ties keep the first encountered valid link), validates
  the candidate URL with `UrlValidator`; invalid/private links are skipped.
- Raises `PolicyDiscoveryError("Privacy policy link not found")` if no valid link matches.
- Raises `PolicyDiscoveryError("Unable to discover privacy policy")` on navigation/browser failure.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urljoin

from pydantic import BaseModel, ConfigDict, Field

from backend.utils.browser_security import (
    BrowserSecurityPolicy,
    run_with_windows_proactor,
    safe_browser_page,
    validate_agent_target_url,
)
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.policy_discovery")

DEFAULT_DISCOVERY_WAIT_MS = 2000
ERR_POLICY_NOT_FOUND = "Privacy policy link not found"
ERR_UNABLE_TO_DISCOVER = "Unable to discover privacy policy"

_EXTRACT_LINKS_JS = """
elements => elements.map(el => ({
    text: (el.innerText || el.textContent || ""),
    href: el.href || el.getAttribute("href") || null
}))
"""


class PolicyDiscoveryError(ValueError):
    """Raised when no valid privacy policy link is found or discovery fails.

    Subclasses `ValueError` (analogous to Java `IllegalArgumentException`) so
    API routes return HTTP 400 with safe, original-parity error messages.
    """


class PolicyDiscoveryResult(BaseModel):
    """Structured result of automatic privacy policy discovery."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    requested_url: str
    final_url: str
    policy_url: str = Field(..., alias="policyUrl")
    score: int = Field(..., ge=1)
    candidates_evaluated: int = Field(default=0, ge=0)

    def to_api_dict(self) -> dict[str, str]:
        """Return exact original `/api/policy/discover` JSON response shape."""
        return {"policyUrl": self.policy_url}


def score_policy_link(text: str | None, href: str | None) -> int:
    """Compute exact additive hyperlink relevance score matching `PolicyDiscoveryService.java`."""
    lower_text = (text or "").lower()
    lower_href = (href or "").lower()

    score = 0
    if "privacy policy" in lower_text:
        score += 10
    if "privacy statement" in lower_text:
        score += 10
    if "privacy notice" in lower_text:
        score += 10
    if lower_text.strip() == "privacy":
        score += 8
    if "privacy" in lower_href:
        score += 5

    return score


def resolve_candidate_url(raw_href: str | None, *, base_url: str) -> str | None:
    """Convert relative `href` to an absolute URL using `base_url`; return None if empty."""
    if raw_href is None:
        return None
    stripped = raw_href.strip()
    if not stripped:
        return None
    return urljoin(base_url, stripped)


def select_best_policy_link(
    links: Sequence[Mapping[str, Any]],
    *,
    base_url: str,
    validator: UrlValidator,
) -> tuple[str | None, int]:
    """Select the highest-scoring valid public policy URL preserving original tie behavior."""
    best_url: str | None = None
    best_score = 0

    for link in links:
        raw_href = link.get("href")
        resolved_href = resolve_candidate_url(
            raw_href if isinstance(raw_href, str) else None,
            base_url=base_url,
        )
        if resolved_href is None:
            continue

        raw_text = link.get("text")
        score = score_policy_link(
            raw_text if isinstance(raw_text, str) else "",
            resolved_href,
        )

        # Strict `>` preserves original Java tie-breaking (first valid link wins ties).
        if score > best_score:
            try:
                validated_href = validator.validate(resolved_href)
            except UrlValidationError:
                continue
            best_score = score
            best_url = validated_href

    return best_url, best_score


class PolicyDiscoveryService:
    """Discovers a website's probable privacy policy URL inside hardened Chromium."""

    def __init__(
        self,
        *,
        validator: UrlValidator | None = None,
        policy: BrowserSecurityPolicy | None = None,
        wait_ms: int = DEFAULT_DISCOVERY_WAIT_MS,
        playwright_starter: Callable[[], Awaitable[Any]] | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._validator = validator
        self._policy = policy
        self._wait_ms = max(0, wait_ms)
        self._playwright_starter = playwright_starter
        self._semaphore = semaphore

    async def _discover_impl(
        self,
        validated_url: str,
        active_validator: UrlValidator,
    ) -> PolicyDiscoveryResult:
        async with safe_browser_page(
            validated_url,
            validator=active_validator,
            policy=self._policy,
            wait_ms=self._wait_ms,
            playwright_starter=self._playwright_starter,
            semaphore=self._semaphore,
        ) as session:
            links = await session.page.locator("a[href]").evaluate_all(_EXTRACT_LINKS_JS)
            safe_links = list(links) if isinstance(links, Sequence) else []
            best_url, best_score = select_best_policy_link(
                safe_links,
                base_url=session.final_url,
                validator=active_validator,
            )

            if best_url is None:
                raise PolicyDiscoveryError(ERR_POLICY_NOT_FOUND)

            logger.info(
                "Policy link discovered: score=%d candidates=%d",
                best_score,
                len(safe_links),
            )
            return PolicyDiscoveryResult(
                requested_url=validated_url,
                final_url=session.final_url,
                policyUrl=best_url,
                score=best_score,
                candidates_evaluated=len(safe_links),
            )

    async def discover_policy_details(self, url: str) -> PolicyDiscoveryResult:
        """Navigate safely to `url`, score hyperlinks, and return the best valid match."""
        active_validator = self._validator or UrlValidator()
        validated_url = validate_agent_target_url(url, active_validator)

        try:
            if self._playwright_starter is None:
                return await run_with_windows_proactor(
                    lambda: self._discover_impl(validated_url, active_validator)
                )
            return await self._discover_impl(validated_url, active_validator)
        except (UrlValidationError, PolicyDiscoveryError):
            raise
        except Exception as exc:
            logger.error("Policy discovery failed: %s", type(exc).__name__)
            raise PolicyDiscoveryError(ERR_UNABLE_TO_DISCOVER) from exc

    async def discover_policy(self, url: str) -> str:
        """Return only the discovered privacy policy URL string."""
        result = await self.discover_policy_details(url)
        return result.policy_url


async def discover_policy(
    url: str,
    *,
    validator: UrlValidator | None = None,
    policy: BrowserSecurityPolicy | None = None,
    wait_ms: int = DEFAULT_DISCOVERY_WAIT_MS,
    playwright_starter: Callable[[], Awaitable[Any]] | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> str:
    """Convenience wrapper returning the discovered privacy policy URL."""
    service = PolicyDiscoveryService(
        validator=validator,
        policy=policy,
        wait_ms=wait_ms,
        playwright_starter=playwright_starter,
        semaphore=semaphore,
    )
    return await service.discover_policy(url)
