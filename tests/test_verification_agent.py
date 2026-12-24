"""Automated tests for Verification Agent and corrective LangGraph workflow."""

from __future__ import annotations

import asyncio

import pytest

from backend.agents import (
    VerificationAgent,
    verify_cookie_analysis_results,
    verify_policy_analysis_results,
)
from backend.services.groq_client import MSG_COOKIE_TEMP_UNAVAILABLE
from backend.services.recommendation import REASON_ESSENTIAL
from backend.utils.url_validation import UrlValidator

FIXED_NOW = 1_766_000_000


def _mock_resolver(host: str, _port: int) -> list[str]:
    if host == "example.com":
        return ["93.184.216.34"]
    raise OSError("unknown host")


@pytest.fixture
def validator() -> UrlValidator:
    return UrlValidator(resolver=_mock_resolver)


def _valid_cookie() -> dict:
    return {
        "name": "AEC",
        "domain": ".example.com",
        "path": "/",
        "expires": -1.0,
        "secure": True,
        "httpOnly": True,
        "sameSite": "LAX",
        "category": "Essential",
        "party": "First-party",
        "aiExplanation": "Essential security cookie.",
        "riskScore": 0,
        "riskLevel": "Low",
        "recommendation": "Accept",
        "recommendationReason": REASON_ESSENTIAL,
    }


def test_cookie_verification_passes_and_detects_cookie_value_leak() -> None:
    report = verify_cookie_analysis_results([_valid_cookie()], now_epoch=FIXED_NOW)
    assert report.passed is True
    assert report.route == "finalize"

    leaked = _valid_cookie()
    leaked["value"] = "SECRET_TOKEN_VALUE"
    leaked_report = verify_cookie_analysis_results([leaked], now_epoch=FIXED_NOW)
    assert leaked_report.passed is False
    assert leaked_report.route == "terminate_error"
    assert any("forbidden" in i for i in leaked_report.fatal_issues)


def test_cookie_verification_routes_tampered_scores_and_missing_fields() -> None:
    tampered = _valid_cookie()
    tampered["riskScore"] = 95
    report = verify_cookie_analysis_results([tampered], now_epoch=FIXED_NOW)
    assert report.route == "recompute_deterministic"

    missing = _valid_cookie()
    del missing["domain"]
    miss_report = verify_cookie_analysis_results([missing], now_epoch=FIXED_NOW)
    assert miss_report.route == "rescan_cookies"

    missing_expl = _valid_cookie()
    missing_expl["aiExplanation"] = MSG_COOKIE_TEMP_UNAVAILABLE
    expl_report = verify_cookie_analysis_results([missing_expl], now_epoch=FIXED_NOW)
    assert expl_report.route == "retry_explanations"


def test_corrective_workflow_fixes_tampered_cookie_and_traces_safely() -> None:
    tampered = _valid_cookie()
    tampered["riskScore"] = 88

    async def fix(route, payload):
        assert route == "recompute_deterministic"
        fixed = dict(payload[0])
        fixed["riskScore"] = 0
        return [fixed]

    agent = VerificationAgent(corrective_handler=fix, max_retries=1, now_epoch=FIXED_NOW)
    state = asyncio.run(agent.run("cookie_scan", [tampered]))

    assert state["status"] == "completed"
    assert state["retry_count"] == 1
    assert state["payload"][0]["riskScore"] == 0
    assert [t["decision"] for t in state["traces"]] == [
        "recompute_deterministic",
        "reverify",
        "finalize",
        "finalize",
    ]
    # Traces must never contain secrets, values, or private reasoning keys.
    allowed_trace_keys = {
        "step",
        "node",
        "tool",
        "decision",
        "status",
        "retry_count",
        "issue_count",
    }
    for entry in state["traces"]:
        assert set(entry.keys()) == allowed_trace_keys


def test_retry_exhaustion_on_missing_explanation_finalizes_gracefully() -> None:
    bad_cookie = _valid_cookie()
    bad_cookie["aiExplanation"] = MSG_COOKIE_TEMP_UNAVAILABLE

    async def still_failing(_route, payload):
        return payload

    agent = VerificationAgent(
        corrective_handler=still_failing,
        max_retries=1,
        now_epoch=FIXED_NOW,
    )
    state = asyncio.run(agent.run("cookie_scan", [bad_cookie]))

    assert state["status"] == "completed"
    assert state["retry_count"] == 1
    assert any("exhausted" in w.lower() for w in state["report"]["warnings"])


def test_policy_verification_citations_unsupported_claims_and_additional_retrieval(
    validator: UrlValidator,
) -> None:
    payload = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 120,
        "retrievedChunks": 1,
        "analysis": "Data is retained for 36 months under GDPR (Excerpt 9).",
        "evidence": ["We use cookies on this site."],
    }
    report = verify_policy_analysis_results(
        payload,
        validator=validator,
        can_retrieve_more=True,
    )
    assert report.passed is False
    assert report.route == "retrieve_additional"
    assert any("Excerpt 9" in i for i in report.recoverable_issues)
    assert any("36 months" in w for w in report.warnings)
    assert any("GDPR" in w for w in report.warnings)

    # Fatal when URL is private or evidence empty
    bad_url = dict(payload, policyUrl="http://127.0.0.1/privacy")
    assert verify_policy_analysis_results(bad_url, validator=validator).route == "terminate_error"

    no_ev = dict(payload, evidence=[])
    assert verify_policy_analysis_results(no_ev, validator=validator).route == "terminate_error"


def test_deadline_and_step_limit_terminate_safely(validator: UrlValidator) -> None:
    agent = VerificationAgent(validator=validator, deadline_seconds=0.0)
    state = asyncio.run(agent.run("cookie_scan", [_valid_cookie()]))
    assert state["status"] == "failed"
    assert any("deadline" in i.lower() for i in state["report"]["fatal_issues"])
