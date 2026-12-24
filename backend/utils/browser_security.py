"""Playwright browser security guard, timeouts, resource bounds, and guaranteed cleanup.

All browser navigation performed by services or LangGraph agents MUST go through
this module so URL validation cannot be bypassed.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from backend.config import Settings, get_settings
from backend.utils.url_validation import UrlValidationError, UrlValidator

logger = logging.getLogger("cookielens.browser_security")

# Per-event-loop shared semaphores so default concurrency limits are actually enforced
# across simultaneous scans without leaking semaphores across event loops.
_LOOP_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    dict[int, asyncio.Semaphore],
] = weakref.WeakKeyDictionary()


def _get_shared_semaphore(max_concurrent: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    per_loop = _LOOP_SEMAPHORES.setdefault(loop, {})
    sem = per_loop.get(max_concurrent)
    if sem is None:
        sem = asyncio.Semaphore(max_concurrent)
        per_loop[max_concurrent] = sem
    return sem

SAFE_CHROMIUM_ARGS: tuple[str, ...] = (
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-background-networking",
    "--disable-extensions",
)


@dataclass(frozen=True)
class BrowserSecurityPolicy:
    """Bounded timeout, request, redirect, and concurrency policy for Chromium."""

    navigation_timeout_ms: int = 30000
    default_timeout_ms: int = 15000
    max_requests_per_page: int = 200
    max_concurrent_contexts: int = 2
    max_redirects: int = 10
    block_service_workers: bool = True
    accept_downloads: bool = False
    launch_args: tuple[str, ...] = SAFE_CHROMIUM_ARGS

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> BrowserSecurityPolicy:
        cfg = settings or get_settings()
        return cls(
            navigation_timeout_ms=cfg.browser_navigation_timeout_ms,
            default_timeout_ms=cfg.browser_default_timeout_ms,
            max_requests_per_page=cfg.browser_max_requests_per_page,
            max_concurrent_contexts=cfg.browser_max_concurrent_contexts,
        )


@dataclass
class RequestGuardStats:
    """Observability counters for outbound browser request validation."""

    allowed_requests: int = 0
    blocked_requests: int = 0
    redirect_checks: int = 0
    request_limit_exceeded: bool = False
    blocked_reasons: list[str] = field(default_factory=list)


@dataclass
class SafeBrowserSession:
    """Active, validated Playwright page along with its guard statistics."""

    page: Any
    context: Any
    final_url: str
    stats: RequestGuardStats


def validate_agent_target_url(url: str, validator: UrlValidator | None = None) -> str:
    """Single-entry guard preventing agents/tools from bypassing URL validation."""
    active_validator = validator or UrlValidator()
    return active_validator.validate(url)


def create_route_handler(
    validator: UrlValidator,
    stats: RequestGuardStats,
    *,
    max_requests: int = 200,
) -> Callable[[Any], Awaitable[None]]:
    """Build an async Playwright route interceptor enforcing URL & budget limits."""

    async def handle_route(route: Any) -> None:
        total_seen = stats.allowed_requests + stats.blocked_requests
        if total_seen >= max_requests:
            stats.blocked_requests += 1
            stats.request_limit_exceeded = True
            logger.warning("Aborting browser request: per-page request limit (%d) reached", max_requests)
            await route.abort()
            return

        request_url = route.request.url
        try:
            validator.validate_request_url(request_url)
        except UrlValidationError as exc:
            stats.blocked_requests += 1
            stats.blocked_reasons.append(str(exc))
            logger.warning("Blocked outbound browser request: %s", exc)
            await route.abort()
            return

        stats.allowed_requests += 1
        await route.continue_()

    return handle_route


def _needs_windows_proactor_thread() -> bool:
    """True on Windows SelectorEventLoop where Playwright subprocesses raise NotImplementedError."""
    if sys.platform != "win32":
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    return isinstance(loop, asyncio.SelectorEventLoop)


async def run_with_windows_proactor(coro_factory: Callable[[], Awaitable[Any]]) -> Any:
    """Run an async Playwright coroutine on a ProactorEventLoop thread when needed on Windows.

    Prevents `NotImplementedError` when Uvicorn is launched with `--reload` on Windows,
    which selects `SelectorEventLoop`. Zero overhead on Linux/macOS or ProactorEventLoop.
    """
    if not _needs_windows_proactor_thread():
        return await coro_factory()

    def _runner() -> Any:
        loop = asyncio.ProactorEventLoop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(coro_factory())
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    return await asyncio.to_thread(_runner)


def create_redirect_watcher(
    validator: UrlValidator,
    stats: RequestGuardStats,
    *,
    max_redirects: int = 10,
) -> tuple[Callable[[Any], None], list[UrlValidationError]]:
    """Attachable response listener validating HTTP 3xx `Location` redirect headers."""
    violations: list[UrlValidationError] = []

    def on_response(response: Any) -> None:
        status = getattr(response, "status", 0)
        if not (300 <= status < 400):
            return

        headers = getattr(response, "headers", None) or {}
        location = headers.get("location") or headers.get("Location")
        if not location:
            return

        # Count only top-level navigation redirects toward `max_redirects` when the
        # Playwright Request object exposes `is_navigation_request()`, while still
        # validating every 3xx `Location` target against SSRF.
        request_obj = getattr(response, "request", None)
        is_nav_fn = getattr(request_obj, "is_navigation_request", None)
        is_navigation = bool(is_nav_fn()) if callable(is_nav_fn) else True

        if is_navigation:
            stats.redirect_checks += 1
            if stats.redirect_checks > max_redirects:
                violations.append(UrlValidationError("Too many redirects"))
                return

        try:
            base_url = getattr(response, "url", None)
            validator.validate_redirect(location, base_url=base_url)
        except UrlValidationError as exc:
            logger.warning("Blocked unsafe redirect target: %s", exc)
            violations.append(exc)

    return on_response, violations


async def _default_playwright_start() -> Any:
    """Start async Playwright lazily so unit tests don't require Chromium binaries."""
    from playwright.async_api import async_playwright

    return await async_playwright().start()


async def _safe_close(obj: Any, method: str) -> None:
    """Best-effort close/stop helper ensuring cleanup errors don't mask primary errors."""
    if obj is None:
        return
    closer = getattr(obj, method, None)
    if closer is None:
        return
    try:
        result = closer()
        if asyncio.iscoroutine(result):
            await result
    except Exception as exc:
        logger.warning("Cleanup error calling %s: %s", method, type(exc).__name__)


@asynccontextmanager
async def safe_browser_page(
    url: str,
    *,
    validator: UrlValidator | None = None,
    policy: BrowserSecurityPolicy | None = None,
    wait_ms: int = 2000,
    playwright_starter: Callable[[], Awaitable[Any]] | None = None,
    semaphore: asyncio.Semaphore | None = None,
) -> AsyncIterator[SafeBrowserSession]:
    """Open a hardened Chromium page to `url` with strict validation and guaranteed cleanup.

    Steps:
    1. Pre-validate `url` before launching Chromium (blocks bad URLs with zero browser cost).
    2. Acquire a concurrency semaphore to bound resource consumption.
    3. Launch headless Chromium with service workers & downloads disabled and strict timeouts.
    4. Register `context.route("**/*")` request guard AND HTTP 3xx redirect watcher.
    5. Navigate, abort on redirect violations, wait briefly, and re-validate final `page.url`.
    6. Always close `page`, `context`, `browser`, and stop `playwright` in `finally`.
    """
    active_validator = validator or UrlValidator()
    active_policy = policy or BrowserSecurityPolicy.from_settings()
    validated_url = active_validator.validate(url)

    active_semaphore = (
        semaphore
        if semaphore is not None
        else _get_shared_semaphore(active_policy.max_concurrent_contexts)
    )
    starter = playwright_starter or _default_playwright_start
    stats = RequestGuardStats()

    async with active_semaphore:
        playwright = None
        browser = None
        context = None
        page = None
        try:
            playwright = await starter()
            browser = await playwright.chromium.launch(
                headless=True,
                args=list(active_policy.launch_args),
            )
            context = await browser.new_context(
                service_workers="block" if active_policy.block_service_workers else "allow",
                accept_downloads=active_policy.accept_downloads,
            )
            context.set_default_timeout(active_policy.default_timeout_ms)
            context.set_default_navigation_timeout(active_policy.navigation_timeout_ms)

            route_handler = create_route_handler(
                active_validator,
                stats,
                max_requests=active_policy.max_requests_per_page,
            )
            await context.route("**/*", route_handler)

            page = await context.new_page()
            on_response, redirect_violations = create_redirect_watcher(
                active_validator,
                stats,
                max_redirects=active_policy.max_redirects,
            )
            page.on("response", on_response)

            await page.goto(
                validated_url,
                timeout=active_policy.navigation_timeout_ms,
                wait_until="load",
            )
            if redirect_violations:
                raise redirect_violations[0]

            if wait_ms > 0:
                await page.wait_for_timeout(wait_ms)

            if redirect_violations:
                raise redirect_violations[0]

            final_url = active_validator.validate(page.url)
            yield SafeBrowserSession(
                page=page,
                context=context,
                final_url=final_url,
                stats=stats,
            )
        finally:
            await _safe_close(page, "close")
            await _safe_close(context, "close")
            await _safe_close(browser, "close")
            await _safe_close(playwright, "stop")
