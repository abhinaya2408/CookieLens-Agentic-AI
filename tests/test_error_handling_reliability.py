"""End-to-end error handling and reliability tests (Feature 31).

Covers:
- Invalid URLs & restricted network destinations (HTTP 400, no secrets/stack traces)
- Database connection failures (HTTP 503, no credentials/DSN leaked)
- Workflow deadline timeouts (HTTP 504)
- Internal agent/workflow crashes & recursion limit exhaustion (HTTP 500, sanitized logs)
- Invalid tool/workflow return shapes (HTTP 500, never silently returns 200 [] or saves history)
- Empty cookie scan results (valid 200 [])
- Missing privacy policy / extraction failures (HTTP 400)
- Groq API failures, missing AI config, and HTTP 429 rate-limit fallback messages
- Unexpected server exceptions (HTTP 500, generic detail, no stack trace/secrets)
- Frontend & extension recovery (buttons re-enabled, 504 / backend offline messaging)
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.database.session import DatabaseConnectionError, get_db
from backend.main import create_app
from backend.services.groq_client import GroqService
from backend.services.policy_discovery import PolicyDiscoveryError
from backend.services.policy_extraction import PolicyExtractionError
from backend.workflows.end_to_end_graph import AgenticExecutionResult, AgenticOrchestrator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
POPUP_JS = PROJECT_ROOT / "extension" / "popup.js"


def _make_fake_orchestrator(result: AgenticExecutionResult) -> SimpleNamespace:
    return SimpleNamespace(execute=AsyncMock(return_value=result))


def test_scan_invalid_url_and_restricted_network_return_400_without_internals() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    with TestClient(app) as client:
        for bad_url in ("not-a-url", "ftp://example.com", "http://127.0.0.1:8080"):
            resp = client.get("/api/scan", params={"url": bad_url})
            assert resp.status_code == 400
            body = resp.json()
            assert "detail" in body
            assert "Traceback" not in resp.text


def test_scan_deadline_timeout_returns_504_and_never_saves_history() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    history_saved = []

    class _SpyHistory:
        def save_history(self, *_args, **_kwargs) -> None:
            history_saved.append(True)

    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="cookie_scan",
            final_response={"detail": "Analysis request timed out."},
            errors=["Analysis request timed out."],
            terminated_reason="deadline_exceeded",
        )
    )
    from backend.routes.cookies import get_history_service

    app.dependency_overrides[get_history_service] = lambda: _SpyHistory()
    with TestClient(app) as client:
        resp = client.get("/api/scan", params={"url": "https://example.com"})
    assert resp.status_code == 504
    assert resp.json() == {"detail": "Analysis request timed out."}
    assert history_saved == []


def test_scan_workflow_error_and_invalid_result_return_500_without_claiming_success() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    history_saved = []

    class _SpyHistory:
        def save_history(self, *_args, **_kwargs) -> None:
            history_saved.append(True)

    from backend.routes.cookies import get_history_service

    app.dependency_overrides[get_history_service] = lambda: _SpyHistory()

    # Case 1: internal workflow_error
    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="cookie_scan",
            final_response={"detail": "Unable to complete analysis due to an internal workflow error."},
            errors=["Unable to complete analysis due to an internal workflow error."],
            terminated_reason="workflow_error",
        )
    )
    with TestClient(app) as client:
        resp = client.get("/api/scan", params={"url": "https://example.com"})
    assert resp.status_code == 500
    assert history_saved == []

    # Case 2: empty errors list, but invalid non-list final_response must NOT return 200 []
    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="cookie_scan",
            final_response=None,
            errors=[],
            terminated_reason="completed",
        )
    )
    with TestClient(app) as client:
        resp = client.get("/api/scan", params={"url": "https://example.com"})
    assert resp.status_code == 500
    assert "did not return a valid result" in resp.json()["detail"]
    assert history_saved == []

    # Case 3: valid empty cookie list returns 200 [] and saves history
    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="cookie_scan",
            final_response=[],
            errors=[],
            terminated_reason="completed",
        )
    )
    with TestClient(app) as client:
        resp = client.get("/api/scan", params={"url": "https://example.com"})
    assert resp.status_code == 200
    assert resp.json() == []
    assert len(history_saved) == 1


def test_policy_routes_reject_malformed_results_and_surface_timeouts() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))

    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="policy_discover",
            final_response={},
            errors=[],
            terminated_reason="completed",
        )
    )
    with TestClient(app) as client:
        disc = client.get("/api/policy/discover", params={"url": "https://example.com"})
    assert disc.status_code == 500

    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="policy_analyze",
            final_response={"policyUrl": "https://example.com/privacy"},  # missing 4 keys
            errors=[],
            terminated_reason="completed",
        )
    )
    with TestClient(app) as client:
        ana = client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"})
    assert ana.status_code == 500

    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="policy_analyze",
            final_response={"detail": "Analysis request timed out."},
            errors=["Analysis request timed out."],
            terminated_reason="deadline_exceeded",
        )
    )
    with TestClient(app) as client:
        timeout_resp = client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"})
    assert timeout_resp.status_code == 504

    app.state.agentic_orchestrator = _make_fake_orchestrator(
        AgenticExecutionResult(
            operation="policy_analyze",
            final_response={"detail": "Analysis exceeded maximum workflow steps."},
            errors=["Analysis exceeded maximum workflow steps."],
            terminated_reason="recursion_limit_exceeded",
        )
    )
    with TestClient(app) as client:
        rec_resp = client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"})
    assert rec_resp.status_code == 500

    # Missing policy / extraction failure via service override returns 400
    class _FailDiscover:
        async def discover_policy(self, _url: str) -> str:
            raise PolicyDiscoveryError("Privacy policy link not found")

    class _FailAnalyze:
        async def analyze_policy(self, _url: str):
            raise PolicyExtractionError("Privacy policy text not found")

    app.state.policy_discovery_service = _FailDiscover()
    app.state.policy_analysis_service = _FailAnalyze()
    with TestClient(app) as client:
        assert client.get("/api/policy/discover", params={"url": "https://example.com"}).status_code == 400
        assert client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"}).status_code == 400


def test_database_and_unexpected_errors_never_leak_secrets_or_stack_traces(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    secret = "SUPER_SECRET_DB_PASSWORD_XYZ"

    def _failing_db():
        raise DatabaseConnectionError(f"mysql://root:{secret}@internal-db:3306/cookielens")

    app.dependency_overrides[get_db] = _failing_db

    with caplog.at_level(logging.ERROR, logger="cookielens"):
        with TestClient(app, raise_server_exceptions=False) as client:
            db_resp = client.get("/api/history")

    assert db_resp.status_code == 503
    assert db_resp.json() == {"detail": "Database connection unavailable"}
    assert secret not in db_resp.text
    assert secret not in caplog.text

    # Unhandled exception returns generic 500 without secret or traceback
    @app.get("/_test_boom")
    async def _boom():
        raise RuntimeError(f"boom {secret}")

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="cookielens"):
        with TestClient(app, raise_server_exceptions=False) as client:
            boom_resp = client.get("/_test_boom")

    assert boom_resp.status_code == 500
    assert boom_resp.json() == {"detail": "Internal server error"}
    assert secret not in boom_resp.text
    assert secret not in caplog.text
    assert "Traceback" not in boom_resp.text


@pytest.mark.anyio
async def test_orchestrator_catches_unexpected_exception_and_recursion_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "SENSITIVE_INTERNAL_TOKEN_999"

    class _ExplodingGraph:
        async def ainvoke(self, *_args, **_kwargs):
            raise RuntimeError(f"tool crashed: {secret}")

    class _RecursionGraph:
        async def ainvoke(self, *_args, **_kwargs):
            class GraphRecursionError(RuntimeError):
                pass

            raise GraphRecursionError("limit hit")

    orch = AgenticOrchestrator()
    orch.build_graph = lambda: _ExplodingGraph()  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="cookielens.end_to_end"):
        res = await orch.execute("cookie_scan", website_url="https://example.com")
    assert res.terminated_reason == "workflow_error"
    assert res.errors == ["Unable to complete analysis due to an internal workflow error."]
    assert secret not in str(res.model_dump())
    assert secret not in caplog.text

    orch.build_graph = lambda: _RecursionGraph()  # type: ignore[method-assign]
    rec = await orch.execute("cookie_scan", website_url="https://example.com")
    assert rec.terminated_reason == "recursion_limit_exceeded"
    assert rec.errors == ["Analysis exceeded maximum workflow steps."]


@pytest.mark.anyio
async def test_groq_missing_config_and_rate_limit_fall_back_safely() -> None:
    unconfigured = GroqService(
        settings=Settings(app_env="test", groq_api_key="", groq_model="openai/gpt-oss-20b")
    )
    assert await unconfigured.aexplain_cookie(
        name="NID", domain=".google.com", category="Advertising", party="First-party"
    ) == "AI configuration is missing."
    assert await unconfigured.aanalyze_policy("Excerpt 1: sample") == "AI configuration is missing."

    attempts = 0

    def _rate_limited(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": "rate_limit"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    client = GroqService(
        settings=Settings(
            app_env="test",
            groq_api_key="test-key",
            groq_model="openai/gpt-oss-20b",
            groq_max_retries=1,
        ),
        async_transport=httpx.MockTransport(_rate_limited),
        async_sleep=_no_sleep,
    )
    cookie_msg = await client.aexplain_cookie(
        name="NID", domain=".google.com", category="Advertising", party="First-party"
    )
    assert cookie_msg == "AI explanation temporarily unavailable."
    assert attempts == 2  # initial + 1 bounded retry

    attempts = 0
    policy_msg = await client.aanalyze_policy("Excerpt 1: sample")
    assert policy_msg == "Policy analysis temporarily unavailable."
    assert attempts == 2


def test_extension_fetch_with_timeout_handles_all_error_codes_and_offline() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")

    source = POPUP_JS.read_text(encoding="utf-8")
    start_idx = source.index("async function fetchWithTimeout(")
    fn_src = source[start_idx:]

    script = f"""
let mode = 400;
global.fetch = async () => {{
  if (mode === 'offline') throw new TypeError('Failed to fetch');
  if (mode === 'abort') {{
    const e = new Error('aborted');
    e.name = 'AbortError';
    throw e;
  }}
  return {{ ok: mode === 200, status: mode }};
}};

{fn_src}

(async () => {{
  const cases = [400, 404, 429, 500, 503, 504, 418, 'offline', 'abort'];
  const out = {{}};
  for (const c of cases) {{
    mode = c;
    try {{
      await fetchWithTimeout('http://localhost:8080/api/scan?url=https://example.com');
      out[c] = 'OK';
    }} catch (err) {{
      out[c] = err.message;
    }}
  }}
  console.log(JSON.stringify(out));
}})();
"""
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    res = json.loads(proc.stdout)

    assert res["400"] == "Unable to process this request. Check the website URL."
    assert res["404"] == "Requested information could not be found."
    assert res["429"] == "Too many requests. Please try again later."
    assert res["500"] == "CookieLens server encountered an error."
    assert res["503"] == "Service temporarily unavailable."
    assert res["504"] == "The request is taking too long. Please try again."
    assert res["418"] == "Request failed. Please try again."
    assert res["offline"] == "Unable to connect to CookieLens server. Make sure the CookieLens backend is running."
    assert res["abort"] == "The request is taking too long. Please try again."
