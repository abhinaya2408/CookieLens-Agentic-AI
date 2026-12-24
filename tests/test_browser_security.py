"""Unit tests for browser security guards, timeouts, redirects, and guaranteed cleanup.

All Playwright objects are mocked so no real browser launch or private network scan occurs.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.utils.browser_security import (
    BrowserSecurityPolicy,
    RequestGuardStats,
    create_redirect_watcher,
    create_route_handler,
    safe_browser_page,
    validate_agent_target_url,
)
from backend.utils.url_validation import (
    ERR_PRIVATE_NETWORK,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
)


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host in {"example.com", "cdn.example.com"}:
        return ["93.184.216.34"]
    if host == "internal.example.com":
        return ["10.0.0.10"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _make_fake_playwright(
    *,
    final_url: str = "https://example.com/final",
    goto_side_effect: Exception | None = None,
    response_events: list[SimpleNamespace] | None = None,
):
    listeners: dict[str, list] = {}

    page = MagicMock()
    page.url = final_url
    page.close = AsyncMock()
    page.wait_for_timeout = AsyncMock()

    def on(event: str, callback) -> None:
        listeners.setdefault(event, []).append(callback)

    page.on.side_effect = on

    async def goto(_url: str, **_kwargs) -> None:
        if goto_side_effect is not None:
            raise goto_side_effect
        for resp in response_events or []:
            for cb in listeners.get("response", []):
                cb(resp)

    page.goto = AsyncMock(side_effect=goto)

    context = MagicMock()
    context.route = AsyncMock()
    context.new_page = AsyncMock(return_value=page)
    context.set_default_timeout = MagicMock()
    context.set_default_navigation_timeout = MagicMock()
    context.close = AsyncMock()

    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()

    chromium = MagicMock()
    chromium.launch = AsyncMock(return_value=browser)

    playwright = MagicMock()
    playwright.chromium = chromium
    playwright.stop = AsyncMock()

    starter = AsyncMock(return_value=playwright)
    return starter, playwright, browser, context, page


def test_route_handler_allows_public_and_blocks_non_public(validator: UrlValidator) -> None:
    stats = RequestGuardStats()
    handler = create_route_handler(validator, stats, max_requests=10)

    good_route = SimpleNamespace(
        request=SimpleNamespace(url="https://cdn.example.com/app.js"),
        continue_=AsyncMock(),
        abort=AsyncMock(),
    )
    bad_ip_route = SimpleNamespace(
        request=SimpleNamespace(url="http://127.0.0.1:8080/api/history"),
        continue_=AsyncMock(),
        abort=AsyncMock(),
    )
    file_route = SimpleNamespace(
        request=SimpleNamespace(url="file:///etc/passwd"),
        continue_=AsyncMock(),
        abort=AsyncMock(),
    )

    async def run() -> None:
        await handler(good_route)
        await handler(bad_ip_route)
        await handler(file_route)

    asyncio.run(run())

    good_route.continue_.assert_awaited_once()
    good_route.abort.assert_not_awaited()
    bad_ip_route.abort.assert_awaited_once()
    file_route.abort.assert_awaited_once()
    assert stats.allowed_requests == 1
    assert stats.blocked_requests == 2


def test_route_handler_enforces_request_budget(validator: UrlValidator) -> None:
    stats = RequestGuardStats()
    handler = create_route_handler(validator, stats, max_requests=2)

    routes = [
        SimpleNamespace(
            request=SimpleNamespace(url="https://example.com/a"),
            continue_=AsyncMock(),
            abort=AsyncMock(),
        )
        for _ in range(3)
    ]

    async def run() -> None:
        for route in routes:
            await handler(route)

    asyncio.run(run())

    assert stats.allowed_requests == 2
    assert stats.blocked_requests == 1
    assert stats.request_limit_exceeded is True
    routes[2].abort.assert_awaited_once()


def test_redirect_watcher_blocks_private_and_excessive_redirects(validator: UrlValidator) -> None:
    stats = RequestGuardStats()
    on_response, violations = create_redirect_watcher(validator, stats, max_redirects=2)

    on_response(
        SimpleNamespace(
            status=302,
            url="https://example.com",
            headers={"location": "/step1"},
        )
    )
    assert violations == []

    on_response(
        SimpleNamespace(
            status=301,
            url="https://example.com/step1",
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        )
    )
    assert len(violations) == 1
    assert ERR_PRIVATE_NETWORK in str(violations[0])

    on_response(
        SimpleNamespace(
            status=302,
            url="https://example.com/step2",
            headers={"location": "/step3"},
        )
    )
    assert any("Too many redirects" in str(v) for v in violations)


def test_safe_browser_page_rejects_bad_url_before_launching_browser(
    validator: UrlValidator,
) -> None:
    starter, *_ = _make_fake_playwright()

    async def run() -> None:
        async with safe_browser_page(
            "http://127.0.0.1:8080",
            validator=validator,
            playwright_starter=starter,
        ):
            pytest.fail("Should not yield a page for a loopback URL")

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(run())

    starter.assert_not_awaited()


def test_safe_browser_page_hardens_context_and_cleans_up(validator: UrlValidator) -> None:
    starter, playwright, browser, context, page = _make_fake_playwright(
        final_url="https://example.com/privacy"
    )
    policy = BrowserSecurityPolicy(
        navigation_timeout_ms=12000,
        default_timeout_ms=6000,
        max_requests_per_page=50,
    )

    async def run() -> str:
        async with safe_browser_page(
            "https://example.com",
            validator=validator,
            policy=policy,
            wait_ms=10,
            playwright_starter=starter,
        ) as session:
            return session.final_url

    assert asyncio.run(run()) == "https://example.com/privacy"

    context_kwargs = browser.new_context.call_args.kwargs
    assert context_kwargs["service_workers"] == "block"
    assert context_kwargs["accept_downloads"] is False
    context.set_default_timeout.assert_called_once_with(6000)
    context.set_default_navigation_timeout.assert_called_once_with(12000)
    context.route.assert_awaited_once()
    page.goto.assert_awaited_once_with(
        "https://example.com",
        timeout=12000,
        wait_until="load",
    )
    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


def test_safe_browser_page_cleans_up_on_redirect_violation_and_timeout(
    validator: UrlValidator,
) -> None:
    redirect_resp = SimpleNamespace(
        status=302,
        url="https://example.com",
        headers={"location": "https://internal.example.com/admin"},
    )
    starter, playwright, browser, context, page = _make_fake_playwright(
        response_events=[redirect_resp]
    )

    async def run_redirect() -> None:
        async with safe_browser_page(
            "https://example.com",
            validator=validator,
            playwright_starter=starter,
        ):
            pytest.fail("Should have raised on private redirect")

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        asyncio.run(run_redirect())

    page.close.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()

    starter2, playwright2, browser2, context2, page2 = _make_fake_playwright(
        goto_side_effect=TimeoutError("navigation timed out")
    )

    async def run_timeout() -> None:
        async with safe_browser_page(
            "https://example.com",
            validator=validator,
            playwright_starter=starter2,
        ):
            pytest.fail("Should have raised TimeoutError")

    with pytest.raises(TimeoutError):
        asyncio.run(run_timeout())

    page2.close.assert_awaited_once()
    context2.close.assert_awaited_once()
    browser2.close.assert_awaited_once()
    playwright2.stop.assert_awaited_once()


def test_validate_agent_target_url_blocks_local_files_and_internal_services(
    validator: UrlValidator,
) -> None:
    assert validate_agent_target_url("https://example.com", validator) == "https://example.com"

    with pytest.raises(UrlValidationError, match=ERR_UNSUPPORTED_PROTOCOL):
        validate_agent_target_url("file:///etc/shadow", validator)

    with pytest.raises(UrlValidationError, match=ERR_PRIVATE_NETWORK):
        validate_agent_target_url("https://internal.example.com", validator)


def test_fastapi_maps_url_validation_error_to_http_400(validator: UrlValidator) -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))

    @app.get("/api/_validate_test")
    def validate_test(url: str) -> dict[str, str]:
        return {"url": validator.validate(url)}

    with TestClient(app) as client:
        ok = client.get("/api/_validate_test", params={"url": "https://example.com"})
        assert ok.status_code == 200
        assert ok.json() == {"url": "https://example.com"}

        blocked = client.get("/api/_validate_test", params={"url": "http://127.0.0.1"})
        assert blocked.status_code == 400
        assert blocked.json() == {"detail": ERR_PRIVATE_NETWORK}

        bad_scheme = client.get("/api/_validate_test", params={"url": "file:///etc/passwd"})
        assert bad_scheme.status_code == 400
        assert bad_scheme.json() == {"detail": ERR_UNSUPPORTED_PROTOCOL}


def test_shared_semaphore_reused_within_event_loop() -> None:
    from backend.utils.browser_security import _get_shared_semaphore

    async def check() -> bool:
        s1 = _get_shared_semaphore(2)
        s2 = _get_shared_semaphore(2)
        s3 = _get_shared_semaphore(3)
        return s1 is s2 and s1 is not s3

    assert asyncio.run(check()) is True


def test_redirect_watcher_ignores_subresource_count_but_still_blocks_private_target(
    validator: UrlValidator,
) -> None:
    stats = RequestGuardStats()
    on_response, violations = create_redirect_watcher(validator, stats, max_redirects=1)

    # Subresource 3xx redirects must NOT exhaust top-level `max_redirects`
    for _ in range(5):
        on_response(
            SimpleNamespace(
                status=302,
                url="https://example.com",
                headers={"location": "https://cdn.example.com/pixel.gif"},
                request=SimpleNamespace(is_navigation_request=lambda: False),
            )
        )
    assert stats.redirect_checks == 0
    assert violations == []

    # Subresource redirect to a private IP MUST still be blocked
    on_response(
        SimpleNamespace(
            status=302,
            url="https://example.com",
            headers={"location": "http://127.0.0.1:8080/internal"},
            request=SimpleNamespace(is_navigation_request=lambda: False),
        )
    )
    assert len(violations) == 1
    assert ERR_PRIVATE_NETWORK in str(violations[0])
