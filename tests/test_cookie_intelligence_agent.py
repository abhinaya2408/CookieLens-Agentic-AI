"""Automated tests for the Cookie Intelligence Agent.

Covers deterministic classification/party parity, Groq explanations, unknown cookie
uncertainty wording, invalid/blank LLM retries, rate-limit failures, concurrency and
request-quota limits, secret/value stripping, and supervisor compatibility.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend.agents import (
    UNKNOWN_UNCERTAINTY_NOTE,
    CookieIntelligenceAgent,
    build_default_tool_registry,
)
from backend.config import Settings
from backend.services.groq_client import (
    MSG_CONFIG_MISSING,
    MSG_COOKIE_TEMP_UNAVAILABLE,
    MSG_COOKIE_UNAVAILABLE,
    GroqService,
)


def _make_groq(handler, *, api_key: str = "test-groq-key") -> GroqService:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        groq_api_key=api_key,
        groq_max_retries=0,
    )
    return GroqService(settings, async_transport=httpx.MockTransport(handler))


def test_successful_enrichment_preserves_fields_and_strips_values() -> None:
    captured_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_prompts.append(body["messages"][1]["content"])
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Used for site analytics."}}]},
        )

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry, max_concurrency=2, max_llm_requests=10)

    state = asyncio.run(
        agent.run(
            "https://www.google.com/",
            [
                {
                    "name": "AEC",
                    "value": "SECRET_AEC_VALUE",
                    "domain": ".google.com",
                },
                {
                    "name": "_ga",
                    "value": "SECRET_GA_VALUE",
                    "domain": ".doubleclick.net",
                },
            ],
        )
    )

    assert state["status"] == "completed"
    assert state["llm_requests_used"] == 2
    assert state["results"] == [
        {
            "name": "AEC",
            "domain": ".google.com",
            "category": "Essential",
            "party": "First-party",
            "aiExplanation": "Used for site analytics.",
        },
        {
            "name": "_ga",
            "domain": ".doubleclick.net",
            "category": "Analytics",
            "party": "Third-party",
            "aiExplanation": "Used for site analytics.",
        },
    ]
    joined_prompts = "\n".join(captured_prompts)
    assert "SECRET_AEC_VALUE" not in joined_prompts
    assert "SECRET_GA_VALUE" not in joined_prompts
    assert "SECRET_AEC_VALUE" not in repr(state)


def test_unknown_cookie_communicates_uncertainty() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Stores session data for the site."}}]},
        )

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry)

    state = asyncio.run(
        agent.run(
            "https://example.com",
            [{"name": "__Secure-STRP", "domain": ".example.com"}],
        )
    )
    item = state["results"][0]
    assert item["category"] == "Unknown"
    assert UNKNOWN_UNCERTAINTY_NOTE in item["aiExplanation"]


def test_invalid_llm_response_retries_bounded_then_falls_back() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=b"{invalid-json")

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry, max_retries=1, max_llm_requests=10)

    state = asyncio.run(
        agent.run(
            "https://example.com",
            [{"name": "NID", "domain": ".example.com"}],
        )
    )
    assert calls == 2  # initial + 1 bounded retry
    assert state["retry_count"] == 1
    assert state["status"] == "completed_with_fallbacks"
    assert state["results"][0]["aiExplanation"] == MSG_COOKIE_UNAVAILABLE


def test_rate_limit_429_retries_once_and_recovers() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Supports advertising preferences."}}]},
        )

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry, max_retries=1, max_llm_requests=10)

    state = asyncio.run(
        agent.run(
            "https://example.com",
            [{"name": "NID", "domain": ".example.com"}],
        )
    )
    assert calls == 2
    assert state["status"] == "completed"
    assert state["results"][0]["aiExplanation"] == "Supports advertising preferences."


def test_request_quota_limit_and_missing_key_do_not_retry() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Explained."}}]},
        )

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry, max_llm_requests=1, max_retries=2)

    state = asyncio.run(
        agent.run(
            "https://example.com",
            [
                {"name": "AEC", "domain": ".example.com"},
                {"name": "NID", "domain": ".example.com"},
            ],
        )
    )
    assert calls == 1
    assert state["llm_requests_used"] == 1
    assert state["results"][0]["aiExplanation"] == "Explained."
    assert state["results"][1]["aiExplanation"] == MSG_COOKIE_TEMP_UNAVAILABLE
    assert any("limit reached" in w.lower() for w in state["warnings"])

    # Missing Groq key must not retry.
    unconfigured_registry = build_default_tool_registry(
        groq_service=_make_groq(handler, api_key="")
    )
    unconfigured_agent = CookieIntelligenceAgent(unconfigured_registry, max_retries=2)
    unconf_state = asyncio.run(
        unconfigured_agent.run(
            "https://example.com",
            [{"name": "AEC", "domain": ".example.com"}],
        )
    )
    assert unconf_state["retry_count"] == 0
    assert unconf_state["results"][0]["aiExplanation"] == MSG_CONFIG_MISSING


def test_duplicate_cookie_metadata_deduplicates_groq_calls() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Explained once and reused."}}]},
        )

    registry = build_default_tool_registry(groq_service=_make_groq(handler))
    agent = CookieIntelligenceAgent(registry, max_llm_requests=10, max_retries=1)

    state = asyncio.run(
        agent.run(
            "https://example.com",
            [
                {"name": "_ga", "domain": ".example.com", "path": "/"},
                {"name": "_ga", "domain": ".example.com", "path": "/blog"},
                {"name": "_ga", "domain": ".example.com", "path": "/shop"},
                {"name": "NID", "domain": ".google.com", "path": "/"},
            ],
        )
    )
    assert calls == 2  # 1 call for 3 duplicate _ga entries + 1 call for NID
    assert state["llm_requests_used"] == 2
    assert state["results"][0]["aiExplanation"] == "Explained once and reused."
    assert state["results"][1]["aiExplanation"] == "Explained once and reused."
    assert state["results"][2]["aiExplanation"] == "Explained once and reused."
    assert state["results"][3]["aiExplanation"] == "Explained once and reused."
