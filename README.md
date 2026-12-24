# CookieLens — Agentic AI Edition

**Understand your cookies. Know your risks. Control your privacy.**

This project converts the original **CookieLens** application (Spring Boot + React) into a **genuine Agentic AI-powered Cookie Intelligence and Privacy Assistant** built with **Python, FastAPI, LangGraph, Groq API, Playwright Python, MySQL, SQLAlchemy, HTML5/CSS3/Vanilla JavaScript, and Chrome Extension Manifest V3** — while preserving exact feature, API, database schema, and visual parity.

> **Reference Policy:** The original `../CookieLens` project is treated strictly as a read-only reference. All development, tests, dependencies, and Git history live exclusively inside `CookieLens-Agentic-Ai`.

---

## Current Status

- **Completed:**
  - **Feature 1** — Original CookieLens project analysis & parity documentation ([docs/FEATURE_PARITY.md](docs/FEATURE_PARITY.md)).
  - **Feature 2** — Python & FastAPI project initialization (`backend/main.py`, `backend/config.py`, `GET /api/hello`, strict CORS, lifespan handling, `.env.example`, `requirements.txt`, virtual environment, and automated tests).
  - **Feature 3** — MySQL database integration using SQLAlchemy + PyMySQL (`backend/database/`, connection pooling, `ScanHistory` ORM parity, `ScanHistoryRepository`, `get_db` dependency, transaction management, safe failure handling, and isolated tests).
  - **Feature 4** — URL validation & browser security (`backend/utils/url_validation.py`, `backend/utils/browser_security.py`, HTTP `400` handler, [docs/SECURITY.md](docs/SECURITY.md), and unit tests).
  - **Feature 5** — Playwright cookie detection (`backend/services/cookie_detector.py`, reusable LangGraph tool `backend/tools/cookie_detection_tool.py`, immediate cookie value removal, and mocked unit tests).
  - **Feature 6** — Deterministic cookie classification & party identification (`backend/services/cookie_classifier.py`, `backend/services/cookie_party.py`, `backend/tools/cookie_analysis_tools.py`, and parity tests).
  - **Feature 7** — Groq AI integration (`backend/services/groq_client.py`, prompt-injection boundaries, timeouts, `429`/5xx retries, safe logging, original fallbacks, and mocked unit tests).
  - **Feature 8** — Deterministic privacy risk scoring (`backend/services/privacy_risk.py`, `calculate_privacy_risk` LangGraph tool, exact Java weights/thresholds/cap, and controlled-clock parity tests).
  - **Feature 9** — Deterministic cookie recommendation engine (`backend/services/recommendation.py`, `recommend_cookie_action` LangGraph tool, exact Java precedence/actions/reasons, and exhaustive parity tests).
  - **Feature 11** — Automatic privacy policy discovery (`backend/services/policy_discovery.py`, `GET /api/policy/discover?url=...`, `discover_privacy_policy` LangGraph tool, exact Java link scoring, and automated tests).
  - **Feature 12** — Privacy policy text extraction (`backend/services/policy_extraction.py`, `extract_privacy_policy_text` LangGraph tool, `3000ms` JS-render wait, untrusted-data flag, char-count-only logging, and mocked tests).
  - **Feature 13** — Privacy policy RAG retrieval (`backend/services/policy_retrieval.py`, `retrieve_policy_excerpts` LangGraph tool, exact `1000/150/6` & 13-keyword parity, opt-in secondary retrieval hook, and unit tests).
  - **Feature 14** — Complete privacy policy analysis API (`backend/services/policy_analysis.py`, `GET /api/policy/analyze?url=...`, exact 5-key contract, prompt-injection defense, fallback parity, and automated tests).
  - **Feature 15** — LangGraph Agentic AI foundation (`backend/agents/{state,registry,nodes}.py`, `backend/workflows/cookielens_graph.py`, strict per-workflow tool permissions, 3 separate graph paths, bounded retries/recursion, and automated routing tests).
  - **Feature 16** — CookieLens Supervisor Agent (`backend/agents/supervisor.py`, validated structured LLM decisions, strict operation/tool allowlists, deterministic fallback, step/retry/deadline limits, and routing tests).
  - **Feature 17** — Agentic Cookie Detection (`backend/agents/cookie_detection_agent.py`, Observe → Decide → Act → Evaluate LangGraph cycle, honest zero-cookie/access-restriction handling, bounded retries/deadlines, and observation-branching tests).
  - **Feature 18** — Cookie Intelligence Agent (`backend/agents/cookie_intelligence_agent.py`, deterministic classify/party + bounded Groq explanations, unknown-cookie uncertainty, quota/concurrency limits, and retry/fallback tests).
  - **Feature 19** — Privacy Risk and Recommendation Agent (`backend/agents/privacy_risk_agent.py`, deterministic scoring/recommendation coordination, invariant verification, missing-input routing back to earlier tools, zero LLM calls, and parity tests).
  - **Feature 20** — Agentic Privacy Policy Intelligence (`backend/agents/privacy_policy_agent.py`, LangGraph + Groq discovery/analysis, topic-coverage check, bounded additional retrieval, prompt-injection defense, and automated tests).
  - **Feature 21** — Result Verification & Corrective Workflow (`backend/agents/verification_agent.py`, deterministic cookie/policy verification, citation & unsupported-claim checks, bounded corrective routing, sanitized traces, and tests).
  - **Feature 22** — End-to-End Agentic AI Integration (`backend/workflows/end_to_end_graph.py`, `GET /api/scan`, `GET /api/history`, `DELETE /api/history/{id}`, policy routes wired through LangGraph, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and integration tests).
  - **Feature 23** — Complete Scan History Management (`backend/services/history_service.py`, savepoint concurrent duplicate-insert recovery on `uk_website_url`, origin-only normalization, transaction management, and isolated DB tests).
  - **Feature 24** — Original Chrome Extension Migration (`extension/`, byte-for-byte original icons/manifest/HTML/CSS, verified XSS-safe `popup.js`, minimal backend error copy update).
  - **Feature 25** — Pixel-Faithful Web Dashboard Migration (`frontend/`, pure HTML5/CSS3/Vanilla JS + SVG donut/bar charts, byte-for-byte `favicon.svg`, zero React/JSX/`innerHTML`, served by FastAPI on `localhost:8080`).
  - **Feature 26** — Original Charts & Analytics Migration (`frontend/js/charts.js` pure calculation helpers, category horizontal bar chart parity CSS, zero-cookie safety, and Node-backed calculation tests).
  - **Feature 27** — Cookie Details & Interactive Filtering (verified exact web card & extension 7-column table/filter parity, purely local filtering, zero cookie values, and Node-backed filter tests).
  - **Feature 28** — Original Privacy Policy Dashboard (verified web `PolicyAnalyzer` & extension discovery/analysis/7-topic/fallback/evidence UIs, fixed missing `return` on invalid URL in `extension/popup.js`, hardened non-string LLM output & missing-evidence rendering with zero HTML injection, and added Node-backed tests).
  - **Feature 29** — Original Scan History Dashboard (verified web `ScanHistory` & extension dedupe/stats/risk-bar/delete-all UIs, added malformed-URL fallback in `getWebsiteKey` and `Array.isArray` guard in `frontend/js/history.js`, and added Node-backed + isolated SQLAlchemy API tests).
  - **Feature 30** — Expanded Extension Dashboard & Persistent Caching (verified `Expand Analysis ⤢`, `chrome.storage.session` `latestScan` handoff, `chrome.storage.local` `cookielens_scan_<origin>` persistence/restoration with zero Groq/backend calls, cross-origin & tampered-cache isolation, and added cache cleanup on history deletion in `extension/popup.js` with Node-backed tests).
  - **Feature 31** — End-to-End Error Handling & Reliability (sanitized `503`/`500`/`504`/`400` responses, workflow exception & recursion-limit guards, strict route output validation preventing false `200`s, `504` handling in `extension/popup.js`, documented security differences in [docs/SECURITY.md](docs/SECURITY.md), and end-to-end failure tests).
  - **Feature 32** — Complete Feature Parity Testing ([docs/TEST_REPORT.md](docs/TEST_REPORT.md) with actual results: `391 passed, 0 failed, 0 skipped, 0 warnings`, `pip check` clean, 5/5 JS syntax OK, 8/8 SHA-256 asset matches, and honestly documented live smoke-test blockers).
  - **Feature 33** — Complete Visual Parity Verification ([docs/VISUAL_PARITY.md](docs/VISUAL_PARITY.md) — 11 headless Chromium side-by-side screenshot pairs, 8/8 exact SHA-256 asset hashes, 4 chart diffs fixed reducing diff ~31%, 9/11 screens at `0.0%` diff, remaining chart diffs honestly documented).
  - **Feature 34** — Security & Performance Review ([docs/SECURITY_AND_PERFORMANCE.md](docs/SECURITY_AND_PERFORMANCE.md) — 56-file secret/sink/stack scan clean, Groq metadata deduplication in `CookieIntelligenceAgent`, Playwright/DB pooling audit, and public-deployment SSRF requirements).
- **Status:** Core backend, LangGraph multi-agent system, MySQL history, Chrome extension, and Vanilla web dashboard are migrated and tested!

---

## Project Structure

```text
CookieLens-Agentic-Ai/
├── backend/
│   ├── main.py              # FastAPI app, CORS, lifespan, error handler, :8080 entrypoint
│   ├── config.py            # Environment-based Pydantic configuration & safe summary
│   ├── agents/              # State, Registry, Supervisor & all specialized + Verification Agents
│   ├── tools/               # LangGraph tools (detection, classify, party, risk, recommend, policy)
│   ├── workflows/           # StateGraph orchestrators (cookielens_graph, end_to_end_graph)
│   ├── routes/              # API routes (health, cookies, history, policy)
│   ├── services/            # Detector, classifier, party, Groq, risk, rec, policy, history
│   ├── database/            # SQLAlchemy Base, ScanHistory ORM, pooling, session, repository
│   └── utils/               # URL validation (SSRF defense) & Playwright security guards
├── frontend/                # Pure HTML5 + CSS3 + Vanilla JS dashboard (served on :8080)
├── extension/               # Chrome Extension MV3 (unmodified icons, HTML, CSS, manifest)
├── tests/                   # Pytest suite (test_config.py, test_health.py)
├── docs/
│   ├── ARCHITECTURE.md      # Implemented multi-agent LangGraph diagram & example traces
│   ├── FEATURE_PARITY.md    # Complete reference analysis & migration specification
│   └── SECURITY.md          # Browser security controls & remaining SSRF limitations
├── .env.example             # Environment variable placeholders (no real secrets)
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Local Setup & Commands

### 1. Create & Activate Virtual Environment

**Windows PowerShell:**
```powershell
cd CookieLens-Agentic-Ai
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Windows Command Prompt (CMD):**
```cmd
cd CookieLens-Agentic-Ai
python -m venv .venv
.venv\Scripts\activate.bat
```

### 2. Install Dependencies

**Windows PowerShell / CMD:**
```cmd
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your local database and Groq settings (never commit `.env`):

**Windows PowerShell:**
```powershell
Copy-Item .env.example .env
```

**Windows CMD:**
```cmd
copy .env.example .env
```

### 4. Run the FastAPI Application (`http://localhost:8080`)

**Windows PowerShell / CMD:**
```cmd
uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload
```

Or run the module directly (reads `APP_HOST` and `APP_PORT` from `.env`):
```cmd
python -m backend.main
```

Verify connectivity:
```powershell
Invoke-RestMethod http://127.0.0.1:8080/api/hello
```
Expected response: `Welcome to CookieLens!` (`text/plain`).

### 5. Connect & Verify Local MySQL Database

Ensure your local MySQL server is running and contains the existing `cookielens` database (do **not** drop or alter existing tables). Set `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USERNAME`, and `DB_PASSWORD` in `.env`, then run a non-destructive connectivity check:

```cmd
python -c "from backend.database import check_database_connection, create_db_engine; e = create_db_engine(); print(check_database_connection(e)); e.dispose()"
```

Expected output when credentials are valid: `(True, 'ok')`.

### 6. Install Playwright Chromium & Live Smoke Test (Optional)

**Windows PowerShell / CMD:**
```cmd
.\.venv\Scripts\python.exe -m playwright install chromium
```

Run a controlled live smoke test against a public site (only cookie metadata is printed — never values):
```cmd
.\.venv\Scripts\python.exe -c "import asyncio; from backend.services import detect_cookies; r = asyncio.run(detect_cookies('https://example.com')); print(r.final_url, len(r.cookies), [c.to_api_dict() for c in r.cookies[:3]])"
```

### 7. Run Automated Tests

**Windows PowerShell / CMD:**
```cmd
pytest -v
```

---

## Documentation

- [Feature Parity & Migration Specification](docs/FEATURE_PARITY.md) — full inventory of original features, APIs, business rules, database schema, visual assets, extension storage keys, known quirks, security concerns, and migration checklist.

---

## Security Principles

- No hardcoded API keys or database passwords (environment variables / `.env` only).
- `Settings.safe_summary()` never exposes `DB_PASSWORD` or `GROQ_API_KEY` in logs.
- Strict CORS allowlist (local frontend/backend origins + valid `chrome-extension://<32 a-p chars>` IDs only; no wildcard `*`).
- Unhandled server errors return a generic `500` JSON response without stack traces or internal exception text.
- Cookie **values** are never returned in API responses, logged, or sent to the LLM.
