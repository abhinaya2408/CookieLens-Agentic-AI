"""Shared security and browser utilities for CookieLens."""

from backend.utils.browser_security import (
    SAFE_CHROMIUM_ARGS,
    BrowserSecurityPolicy,
    RequestGuardStats,
    SafeBrowserSession,
    create_redirect_watcher,
    create_route_handler,
    safe_browser_page,
    validate_agent_target_url,
)
from backend.utils.url_validation import (
    ERR_INVALID_URL,
    ERR_PRIVATE_NETWORK,
    ERR_UNREACHABLE,
    ERR_UNSUPPORTED_PROTOCOL,
    UrlValidationError,
    UrlValidator,
    extract_origin,
    validate_redirect_url,
    validate_request_url,
    validate_url,
)

__all__ = [
    "BrowserSecurityPolicy",
    "ERR_INVALID_URL",
    "ERR_PRIVATE_NETWORK",
    "ERR_UNREACHABLE",
    "ERR_UNSUPPORTED_PROTOCOL",
    "RequestGuardStats",
    "SAFE_CHROMIUM_ARGS",
    "SafeBrowserSession",
    "UrlValidationError",
    "UrlValidator",
    "create_redirect_watcher",
    "create_route_handler",
    "extract_origin",
    "safe_browser_page",
    "validate_agent_target_url",
    "validate_redirect_url",
    "validate_request_url",
    "validate_url",
]
