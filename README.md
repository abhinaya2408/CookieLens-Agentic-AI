<p align="center">
  <img src="extension/icons/icon128.png" alt="CookieLens Logo" width="88" />
</p>

<h1 align="center">CookieLens</h1>

<p align="center">
  <strong>AI-Powered Cookie Intelligence and Privacy Assistant (Agentic AI Edition)</strong>
</p>

<p align="center">
  Understand your cookies. Know your risks. Control your privacy.
</p>

---

## Problem Statement

Modern websites set numerous browser cookies and link to lengthy privacy policies written in complex legal language. Everyday users struggle to tell which cookies are essential versus tracking-oriented, how cookie security flags affect privacy risk, and what a website actually collects, shares, or retains.

## Proposed Solution

CookieLens is an **Agentic AI-powered privacy analysis application** that automates website cookie inspection, deterministic risk assessment, consent recommendations, and Retrieval-Augmented Generation (RAG) privacy policy summarization across both a web dashboard and a Chrome extension (Manifest V3).

This project preserves full functional, API, database schema, and visual parity with the original Spring Boot + React CookieLens application while migrating the backend to **Python, FastAPI, LangGraph, Playwright Python, SQLAlchemy, and MySQL** and replacing React with **pure HTML5, CSS3, and vanilla JavaScript**.

---

## Original vs. Agentic AI Architecture

| Aspect | Original CookieLens (Spring Boot + React) | CookieLens Agentic AI (FastAPI + LangGraph) |
|---|---|---|
| Backend runtime | Java 25, Spring Boot 4.2, Maven | Python 3.11+, FastAPI, Uvicorn |
| Web frontend | React 19, Vite 8, Recharts 3.11 | Pure HTML5, CSS3, Vanilla JavaScript, Vanilla SVG |
| Chrome extension | Manifest V3 (`popup.html/css/js`, icons) | Manifest V3 (same assets, hardened safety checks) |
| Orchestration | Fixed linear Java service sequence | LangGraph multi-agent state graph with conditional routing |
| Error recovery | Immediate exception to HTTP `400` | Observe/decide/act/evaluate cycles, bounded retries, deadlines (`504`), recursion guard (`500`) |
| LLM usage | Direct sequential Groq HTTP calls | Least-privilege tool execution, prompt-injection XML boundaries, `(name, domain, category, party)` deduplication |
| Result validation | Assumed valid service return | Dedicated `VerificationAgent` checking deterministic parity, citation bounds, and forbidden cookie-value keys |
| Database access | Spring Data JPA / Hibernate (`scan_history`) | SQLAlchemy + PyMySQL preserving exact `scan_history` schema and `uk_website_url` (outside LLM tools) |

---

## Implemented Features

- **Website Cookie Scanning:** Hardened headless Chromium detection with URL/DNS/redirect validation, service worker blocking, download blocking, and immediate cookie value removal.
- **Deterministic Classification and Party Identification:** Exact rule-order parity for `Essential`, `Functional`, `Analytics`, `Advertising`, and `Unknown`, plus `First-party` / `Third-party` detection.
- **Deterministic Privacy Risk Scoring:** Additive `0..100` score across category, party, `Secure`, `HttpOnly`, `SameSite`, and expiration (`> 365` days), mapped to `Low`, `Medium`, and `High`.
- **Advisory Consent Recommendations:** Exact precedence rules producing `Accept`, `Reject`, or `Customize` with corresponding human-readable reasons. Never automatically blocks or modifies cookies.
- **AI Cookie Explanations:** Plain-English explanations (`<= 60` words) via Groq using metadata only (`name`, `domain`, `category`, `party`). Duplicate metadata tuples are deduplicated before calling Groq.
- **Automatic Privacy Policy Discovery:** Cumulative link scoring over `a[href]` elements returning `{"policyUrl": "..."}`.
- **Privacy Policy Extraction and Keyword RAG:** Extracts rendered text, chunks with `1000` characters and `150` overlap, ranks against 13 privacy keywords, retrieves top `6` excerpts, and supports bounded additional retrieval when key topics are missing.
- **Grounded Privacy Policy Analysis:** Summarizes retrieved excerpts with Groq under anti-prompt-injection XML delimiters and displays numbered supporting evidence.
- **LangGraph Multi-Agent Orchestration:** Supervisor, Cookie Detection, Cookie Intelligence, Privacy Risk and Recommendation, Privacy Policy, and Verification agents with isolated per-request state.
- **Scan History Management:** Origin-only (`scheme://host[:port]`) MySQL persistence with duplicate prevention (`uk_website_url`), savepoint recovery for concurrent inserts, retrieval, and deletion.
- **Web Dashboard (Vanilla JS):** Pixel-faithful Cookie Scanner, Privacy Policy Analyzer, Scan History, and SVG Risk/Recommendation charts served from FastAPI on port `8080`.
- **Chrome Extension (Manifest V3):** Popup view (`390px`), maximized expanded dashboard (`?expanded=true`), Risk Donut and Category Bar charts, 7-column searchable/filterable cookie table, policy discovery and analysis (7-topic cards and raw fallback), hostname-deduplicated scan history with risk bars, persistent `chrome.storage.local` caching, `chrome.storage.session` handoff, and cache cleanup upon history deletion.

---

## Technology Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, HTTPX, python-dotenv
- **Agentic AI:** LangGraph, LangChain Core (`StructuredTool`), Groq Chat Completions API (default `openai/gpt-oss-20b`)
- **Browser Automation:** Playwright Python (headless Chromium)
- **Database:** MySQL 8+, SQLAlchemy 2, PyMySQL
- **Frontend:** HTML5, CSS3, Vanilla JavaScript, Vanilla SVG (no React, JSX, Vite, or Recharts)
- **Extension:** Chrome Extension Manifest V3 (`activeTab`, `storage`)
- **Testing:** Pytest, FastAPI TestClient, AnyIO, Node.js (for JS syntax and DOM harness tests)

---

## Agentic AI Architecture

```text
                                 [START]
                                    |
                                    v
                           [supervisor_route]
               (operation allowlist + URL validation)
          /                    |                    \               \
         v                     v                     v               v
[detect_cookies_agent] [policy_discover_agent] [policy_analyze_agent] [finalize_error]
         |                     |                     |               |
         v                     v                     v               v
[intelligence_agent]         [END]            [verify_policy]      [END]
         |                                      /     |     \
         v                                     v      |      v
[risk_recommendation_agent]           [build_policy_  |  [policy_additional_
         |                             response]      |   retrieve_step]
         v                                |           |         |
  [verify_cookies]                        v           v         v
   /     |      \                       [END]  [policy_reanalyze_step]
  v      |       v                                    |
[build_  |  [finalize_error]                         +--> [verify_policy]
 cookie_ |
response]|
  |      +--> bounded corrective retry (detect / intelligence / risk)
  v
[END]
```

Non-agentic direct routes: `GET /api/hello`, `GET /api/history`, `DELETE /api/history/{record_id}`.

### Component Responsibilities

- **Supervisor (`supervisor_route`):** Interprets requested operation (`cookie_scan`, `policy_discover`, `policy_analyze`), validates target URL, enforces least-privilege tool allowlists, and delegates to the matching workflow. Optional LLM recovery planning uses validated JSON (`SupervisorDecision`) with deterministic fallback.
- **Cookie Detection Agent:** Runs an Observe -> Decide -> Act -> Evaluate loop over `detect_website_cookies`. Distinguishes zero observed cookies, slow pages, redirects, transient failures, and access/CAPTCHA restrictions without bypassing protections.
- **Cookie Intelligence Agent:** Runs deterministic `classify_cookie` and `identify_cookie_party`, deduplicates identical `(name, domain, category, party)` tuples, calls Groq within concurrency and quota budgets, and communicates uncertainty for `Unknown` cookies.
- **Privacy Risk and Recommendation Agent:** Deterministic only (zero LLM calls). Executes `calculate_privacy_risk` and `recommend_cookie_action`, verifies invariants, and routes missing upstream inputs back rather than fabricating values.
- **Privacy Policy Agent:** Handles policy URL discovery and RAG policy analysis, evaluates topic coverage, performs bounded targeted secondary retrieval when topics lack evidence, and protects Groq prompts against injection.
- **Verification Agent:** Deterministically validates cookie schema/scores/recommendations/absence of cookie values and checks policy citation bounds and topic coverage. Triggers bounded corrective routing or terminates gracefully on unrecoverable errors.

For complete node/edge definitions, tool schemas, and termination conditions, see [docs/AGENT_ARCHITECTURE.md](docs/AGENT_ARCHITECTURE.md) and [docs/TECHNICAL_WORKFLOW.md](docs/TECHNICAL_WORKFLOW.md).

---

## Core Workflows

### Cookie Analysis Workflow
1. Request enters `GET /api/scan?url=...`.
2. Supervisor validates operation and URL.
3. Cookie Detection Agent scans in an isolated Chromium context and strips cookie values immediately.
4. Cookie Intelligence Agent classifies, identifies party, deduplicates metadata, and generates Groq explanations.
5. Privacy Risk and Recommendation Agent computes scores, levels, recommendations, and reasons deterministically.
6. Verification Agent checks output invariants and absence of forbidden keys (corrective retry if needed).
7. Route validates response shape (`list`), persists origin counts to MySQL `scan_history`, and returns `200 OK`.

### Privacy Policy RAG Workflow
1. Discovery (`GET /api/policy/discover`): scores `a[href]` links in hardened Chromium and returns `{"policyUrl": "..."}`.
2. Analysis (`GET /api/policy/analyze`): extracts visible text -> chunks (`1000` / `150`) -> scores 13 keywords -> selects top `6` -> summarizes with Groq -> verifies citation bounds and topic coverage -> performs bounded additional retrieval if needed -> returns the 5-key JSON payload.

### Database Workflow
- Uses SQLAlchemy `QueuePool` (`pool_size=5`, `max_overflow=10`, `pool_pre_ping=True`, `utf8mb4`).
- Preserves the exact `scan_history` table schema (`id`, `website_url`, `total_cookies`, `low_risk_cookies`, `medium_risk_cookies`, `high_risk_cookies`, `scanned_at`) and unique constraint `uk_website_url`.
- Repeat scans for the same origin update the existing row inside a transaction with savepoint recovery for concurrent inserts.

### Chrome Extension Workflow
- Popup detects the active HTTP/HTTPS tab and restores `chrome.storage.local` key `cookielens_scan_<origin>` without calling the backend or Groq.
- Clicking **Scan Current Website** / **Scan Again** queries `http://localhost:8080/api/scan?url=...` and updates the local cache.
- Clicking **Expand Analysis** stores `{ url, cookies }` under `chrome.storage.session` key `latestScan` and opens `popup.html?expanded=true` maximized with zero rescanning.
- Deleting a website in Scan History deletes all matching backend rows and clears matching local/session caches only after backend deletion succeeds.

---

## REST API Documentation

Full contracts, parameters, error codes, and Postman instructions are in [docs/API.md](docs/API.md).

| Method | Endpoint | Response |
|---|---|---|
| `GET` | `/api/hello` | `200` `text/plain` — `Welcome to CookieLens!` |
| `GET` | `/api/scan?url=...` | `200` JSON array of 14-field cookie objects (no cookie `value`) |
| `GET` | `/api/policy/discover?url=...` | `200` `{"policyUrl": "https://..."}` |
| `GET` | `/api/policy/analyze?url=...` | `200` `{"policyUrl", "totalCharacters", "retrievedChunks", "analysis", "evidence"}` |
| `GET` | `/api/history` | `200` JSON array of camelCase `scan_history` records |
| `DELETE` | `/api/history/{record_id}` | `204` No Content |

### Example `/api/policy/discover` Response
```json
{
  "policyUrl": "https://example.com/privacy"
}
```

### Example `/api/history` Response
```json
[
  {
    "id": 2,
    "websiteUrl": "https://example.com",
    "totalCookies": 5,
    "lowRiskCookies": 2,
    "mediumRiskCookies": 2,
    "highRiskCookies": 1,
    "scannedAt": "2026-12-22T12:30:00"
  }
]
```

---

## Screenshots

These screenshots were captured in headless Chromium (`chromium-1161`) using deterministic sample API fixtures (no live website or user data).

### Web Dashboard — Privacy Overview and Charts
![Web Dashboard Privacy Overview](docs/screenshots/web-scanner-overview.png)

### Web Dashboard — Privacy Policy Analyzer
![Web Dashboard Privacy Policy Analyzer](docs/screenshots/web-policy-analyzer.png)

### Web Dashboard — Scan History
![Web Dashboard Scan History](docs/screenshots/web-scan-history.png)

### Chrome Extension — Popup View
![Chrome Extension Popup](docs/screenshots/extension-popup.png)

### Chrome Extension — Expanded Dashboard
![Chrome Extension Expanded Dashboard](docs/screenshots/extension-expanded-dashboard.png)

---

## Project Directory Structure

```text
CookieLens-Agentic-Ai/
├── backend/
│   ├── main.py                  # FastAPI app, CORS, lifespan, error handlers, static serving
│   ├── config.py                # Pydantic environment settings (secrets repr=False)
│   ├── agents/                  # state, registry, nodes, supervisor, 5 specialized + verification agents
│   ├── tools/                   # Typed LangGraph StructuredTools
│   ├── workflows/               # cookielens_graph.py, end_to_end_graph.py
│   ├── routes/                  # health, cookies, history, policy routes
│   ├── services/                # detector, classifier, party, groq, risk, recommendation, policy, history
│   ├── database/                # base, models, session, repository
│   └── utils/                   # url_validation, browser_security
├── frontend/                    # Pure HTML5/CSS3/Vanilla JS dashboard
│   ├── index.html
│   ├── styles.css
│   ├── favicon.svg
│   └── js/                      # charts.js, policy.js, history.js, app.js
├── extension/                   # Chrome Extension Manifest V3
│   ├── manifest.json
│   ├── popup.html
│   ├── popup.css
│   ├── popup.js
│   └── icons/                   # icon16.png, icon32.png, icon48.png, icon128.png
├── tests/                       # 31 pytest modules (392 automated tests)
├── docs/
│   ├── AGENT_ARCHITECTURE.md    # Implemented LangGraph architecture
│   ├── API.md                   # Complete REST API contract & Postman guide
│   ├── ARCHITECTURE.md          # End-to-end graph diagram & sanitized traces
│   ├── FEATURE_PARITY.md        # Original analysis & complete migration checklist
│   ├── SECURITY.md              # SSRF controls & error-handling differences
│   ├── SECURITY_AND_PERFORMANCE.md # Feature 34 audit report
│   ├── TECHNICAL_WORKFLOW.md    # Runtime flow from startup to response
│   ├── TEST_REPORT.md           # Actual test results & live smoke-test blockers
│   ├── VISUAL_PARITY.md         # Chromium pixel-diff verification report
│   └── screenshots/             # Real captured screenshots
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Setup and Installation

### Prerequisites
- Python 3.11+
- MySQL 8+ (for persistent scan history)
- Node.js (optional, only for running JS syntax and DOM harness tests)
- Google Chrome (for loading the unpacked extension)
- Groq API key (optional; deterministic features run without it and AI explanations fall back cleanly)

### 1. Create and Activate Virtual Environment

**Windows PowerShell:**
```powershell
cd CookieLens-Agentic-Ai
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Windows CMD:**
```cmd
cd CookieLens-Agentic-Ai
python -m venv .venv
.venv\Scripts\activate.bat
```

### 2. Install Python Dependencies
```powershell
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Install Playwright Chromium
```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

### 4. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your local values (never commit `.env`):

```powershell
Copy-Item .env.example .env
```

Key variables in `.env`:
- `APP_HOST=127.0.0.1` and `APP_PORT=8080`
- `DB_HOST`, `DB_PORT`, `DB_NAME=cookielens`, `DB_USERNAME`, `DB_PASSWORD`
- `GROQ_API_KEY` and `GROQ_MODEL=openai/gpt-oss-20b`
- `CORS_ORIGINS` and `CORS_ALLOW_EXTENSION_ORIGINS=true`
- `BROWSER_NAVIGATION_TIMEOUT_MS`, `BROWSER_DEFAULT_TIMEOUT_MS`, `BROWSER_MAX_REQUESTS_PER_PAGE`, `BROWSER_MAX_CONCURRENT_CONTEXTS`

### 5. MySQL Configuration
1. Ensure MySQL is running and contains the `cookielens` database (existing tables and records are preserved; do not drop or truncate them).
2. Verify connectivity without printing credentials:
```powershell
.\.venv\Scripts\python.exe -c "from backend.database import check_database_connection, create_db_engine; e = create_db_engine(); print(check_database_connection(e)); e.dispose()"
```

### 6. Run the Backend and Web Dashboard
```powershell
uvicorn backend.main:app --host 127.0.0.1 --port 8080
```
- Web dashboard: `http://127.0.0.1:8080`
- Health check: `http://127.0.0.1:8080/api/hello`
- OpenAPI docs: `http://127.0.0.1:8080/docs`

### 7. Load the Chrome Extension
1. Open Chrome and navigate to `chrome://extensions/`.
2. Enable **Developer mode**.
3. Click **Load unpacked** and select `CookieLens-Agentic-Ai\extension`.
4. Ensure the FastAPI server is running on `http://localhost:8080`.

### 8. Postman Testing
See the step-by-step Postman collection guide in [docs/API.md](docs/API.md).

---

## Automated Testing

Run the complete test suite:
```powershell
.\.venv\Scripts\python.exe -m pytest -q -W always
```

Latest verified suite run (after Feature 34): **`392 passed in 5.75s`** with zero warnings (mocked Playwright/Groq/DOM harnesses and isolated SQLite databases). See [docs/TEST_REPORT.md](docs/TEST_REPORT.md) for the per-module breakdown (391 tests prior to adding the Feature 34 Groq deduplication test) and live smoke-test commands.

---

## Security and Privacy Considerations

- Actual cookie `value` fields are stripped immediately after extraction and are never stored, logged, returned in API responses, or sent to Groq.
- No hardcoded API keys or database passwords exist; `.env` is ignored by Git.
- Public `http`/`https` validation blocks embedded credentials, localhost, RFC 1918, link-local (`169.254.169.254`), multicast, CGNAT, and DNS-resolved private destinations.
- Scraped cookie metadata and privacy policy text are wrapped inside XML data tags to resist prompt injection.
- Error handlers return generic messages (`500`/`503`/`504`) without stack traces or internal details.
- See [docs/SECURITY.md](docs/SECURITY.md) and [docs/SECURITY_AND_PERFORMANCE.md](docs/SECURITY_AND_PERFORMANCE.md) for full details.

---

## Known Limitations

- **Live smoke tests not run in this build environment:** `.env` / MySQL credentials and `GROQ_API_KEY` were not configured, and Playwright's expected Chromium revision was not installed (older `chromium-1161` was used for offline visual parity screenshots).
- **Name-based cookie classification:** Unknown or vendor-specific cookies fall back to `Unknown` rather than inspecting cookie payloads.
- **No Public Suffix List (eTLD+1):** Party matching follows exact original single-dot stripping and suffix matching.
- **SSRF / public deployment limits:** Application-layer checks cannot prevent DNS rebinding (TOCTOU) or post-response `3xx` socket attempts; public hosting requires container network-level egress blocking, authentication, rate limiting, and HTTPS termination.
- **Heading mismatch in extension policy cards:** Original `GroqService` headings partially overlap `extension/popup.js`'s 7 card titles; unmatched cards show `"Summary unavailable for this topic."`, and completely unrecognized formats fall back to raw text.
- **Undefined CSS classes in original `popup.css`:** Preserved byte-for-byte for visual parity with the original extension.
- **No automated cookie blocking:** Recommendations are strictly advisory.
- **No live screenshot diff of interactive overlays:** Hover tooltips, live loading pulse frames, and Chrome's native extension toolbar window were not separately diffed.

---

## Future Enhancements

- Add eTLD+1 party comparison using the Public Suffix List (as an opt-in enhancement).
- Align `GroqService` policy headings cleanly with the 7 extension summary card titles.
- Add optional authentication, per-IP rate limiting, and CSRF protection for multi-user or hosted deployments.
- Run Playwright scans in an isolated egress-firewalled worker container with persistent browser pooling.
- Add live CI smoke tests against a dedicated test MySQL instance and pinned Playwright Chromium image.
