# CookieLens Agentic AI — Technical Execution Workflow

This document traces the complete runtime execution flow from FastAPI startup to frontend rendering, including agent state updates, tool calls, verification, database persistence, and error handling.

---

## 1. FastAPI Startup & Shutdown (`backend/main.py`)

1. `get_settings()` loads `.env` (if present) and environment variables into a validated Pydantic `Settings` model (`db_password` and `groq_api_key` marked `repr=False`).
2. `configure_logging(log_level)` configures structured console logging without secret values.
3. FastAPI `lifespan` creates the SQLAlchemy `QueuePool` engine (`pool_pre_ping=True`, `utf8mb4`, no eager physical connection until first query) and `sessionmaker` on `app.state`.
4. Strict CORS middleware is registered for `CORS_ORIGINS` plus `^chrome-extension://[a-p]{32}$` (`allow_credentials=False`, methods `GET`, `DELETE`, `OPTIONS`).
5. Exception handlers are registered:
   - `UrlValidationError` -> `400 {"detail": "..."}`
   - `DatabaseConnectionError` -> `503 {"detail": "Database connection unavailable"}` (logs `type(exc).__name__` only)
   - `Exception` -> `500 {"detail": "Internal server error"}` (logs `type(exc).__name__` only)
6. API routers (`/api/hello`, `/api/scan`, `/api/history`, `/api/policy/discover`, `/api/policy/analyze`) are registered before mounting static frontend assets (`/`, `/styles.css`, `/favicon.svg`, `/js/*`).
7. On shutdown, `lifespan` calls `engine.dispose()`.

---

## 2. Cookie Analysis Workflow (`GET /api/scan?url=...`)

```text
User / Extension / Web UI
        |
        v
GET /api/scan?url=https://example.com
        |
        v
backend/routes/cookies.py
  - Resolves AgenticOrchestrator
  - Obtains SQLAlchemy Session via get_db()
        |
        v
AgenticOrchestrator.execute("cookie_scan", website_url=url)
  - Initializes fresh isolated EndToEndState
  - Wraps execution in asyncio.wait_for(..., timeout=120.0)
  - Enforces recursion_limit=24
        |
        v
1) supervisor_route
   - Confirms operation == "cookie_scan"
   - Runs validate_agent_target_url(url) (rejects non-HTTP(S), credentials, private/loopback/DNS-private)
   - Records trace step=1, delegates to detect_cookies_agent
        |
        v
2) detect_cookies_agent (CookieDetectionAgent)
   - Observe -> Decide -> Act -> Evaluate
   - Executes tool "detect_website_cookies" via CookieLensToolRegistry
   - Launches isolated Chromium via safe_browser_page():
       * service_workers="block", accept_downloads=False
       * context.route("**/*") blocks non-public destinations & >200 requests
       * watches 3xx redirects (max 10) & re-validates final page.url
       * extracts 7 metadata fields, sets session expires=-1.0
       * IMMEDIATELY removes cookie "value" field before returning
       * closes page, context, browser, playwright in finally
   - If zero cookies: records honest limitation warning and routes to build_cookie_response
   - If fatal failure / invalid URL / CAPTCHA block: routes to finalize_error
        |
        v
3) intelligence_agent (CookieIntelligenceAgent)
   - Deterministic tools: "classify_cookie", "identify_cookie_party"
   - Deduplicates identical (name, domain, category, party) tuples
   - Calls "explain_cookie_metadata" (GroqService) with concurrency=2, max_llm_requests=25
   - Wraps metadata in <untrusted_cookie_metadata> XML tags
   - Retries transient failures once within budget; appends uncertainty note for Unknown cookies
        |
        v
4) risk_recommendation_agent (PrivacyRiskRecommendationAgent, 0 LLM calls)
   - Deterministic tools: "calculate_privacy_risk", "recommend_cookie_action"
   - Routes missing upstream fields back to detect/intelligence (bounded) instead of fabricating
        |
        v
5) verify_cookies (VerificationAgent)
   - Checks required 14 fields, category/party enums, zero forbidden/value keys
   - Recomputes riskScore, riskLevel, recommendation, recommendationReason to verify exact parity
   - On recoverable issue + remaining retry budget -> targeted corrective node
   - On fatal issue -> finalize_error
   - On pass (or degraded fallback explanation) -> build_cookie_response
        |
        v
6) build_cookie_response
   - Emits exact 14-field dicts in state.final_response, terminated_reason="completed"
        |
        v
backend/routes/cookies.py (Post-Workflow Gate)
  - If result.errors: returns 504 (deadline_exceeded), 500 (workflow_error/recursion_limit_exceeded), or 400
  - Does NOT save history on any error
  - Verifies isinstance(result.final_response, list) (else 500)
  - Calls ScanHistoryService.save_history(db, url, cookies):
      * Normalizes URL to origin (scheme://host[:port])
      * Counts Low/Medium/High cookies
      * Runs parameterized upsert in transaction() with savepoint recovery for uk_website_url
  - Returns HTTP 200 JSON array
```

---

## 3. Privacy Policy Discovery Workflow (`GET /api/policy/discover?url=...`)

1. `supervisor_route` validates operation and website URL.
2. `policy_discover_agent` executes `discover_privacy_policy` via `CookieLensToolRegistry`.
3. `PolicyDiscoveryService` opens `safe_browser_page()` (`service_workers="block"`), waits `2000ms`, re-validates final `page.url()`, scores all `a[href]` links using original cumulative rules (`+10` privacy policy/statement/notice, `+8` exact `"privacy"`, `+5` href contains `"privacy"`), validates candidate URLs, and selects the highest score.
4. Route validates `{"policyUrl": str}` output shape before returning `200 OK` (or `400`/`500`/`504` on error).

---

## 4. Privacy Policy Analysis RAG Workflow (`GET /api/policy/analyze?url=...`)

1. `supervisor_route` validates operation and policy URL.
2. `policy_analyze_agent` runs:
   - `extract_privacy_policy_text` (`safe_browser_page()`, `3000ms` wait, `body.inner_text()`, char cap `500_000`, final URL re-validation, logs character count only).
   - `retrieve_policy_excerpts` (baseline chunks: `1000` chars, `150` overlap, 13 keywords, `score > 0`, stable sort descending, top `6`).
   - `build_policy_context` (`"Excerpt N:\n<chunk>\n\n"`).
   - `analyze_policy_excerpts` (Groq with `<untrusted_policy_excerpts>` XML boundary and anti-injection system instruction).
3. `verify_policy` checks `policyUrl`, non-empty text/evidence, citation bounds, missing privacy topics, and heuristic unsupported-claim warnings.
4. If topics are missing and `additional_retrievals < max_additional_retrievals`:
   - `policy_additional_retrieve_step` calls `retrieve_additional_chunks()` with targeted keywords (`max_additional=3`).
   - If new excerpts are found, `policy_reanalyze_step` regenerates the grounded summary and re-verifies; otherwise proceeds to `build_policy_response`.
5. Route validates the exact 5-key contract (`policyUrl`, `totalCharacters`, `retrievedChunks`, `analysis`, `evidence`) before returning `200 OK`.

---

## 5. Scan History CRUD Workflow (Non-Agentic)

- `GET /api/history` -> `ScanHistoryService.get_history(db)` -> `ScanHistoryRepository.find_all()` -> returns list of `record.to_api_dict()` (camelCase JSON).
- `DELETE /api/history/{record_id}` -> `ScanHistoryService.delete_history(db, record_id)` inside `transaction(db)` -> returns `204 No Content`.
- Neither route invokes LangGraph or Groq.

---

## 6. Frontend & Chrome Extension Consumption

- **Web Dashboard (`frontend/`):** Served directly by FastAPI on `http://127.0.0.1:8080`. Uses Fetch API against relative `/api/*` paths. Renders charts via vanilla SVG (`frontend/js/charts.js`) and all untrusted text via `textContent`.
- **Chrome Extension (`extension/`):** Connects to `http://localhost:8080/api/*`.
  - Popup mode (`390px`): detects active HTTP/HTTPS tab, restores `chrome.storage.local` key `cookielens_scan_<origin>` with zero backend/Groq calls, scans on demand, saves updated cache, and passes `latestScan` via `chrome.storage.session` when clicking `Expand Analysis`.
  - Expanded mode (`?expanded=true`): displays 3 tabs (`Cookie Analysis`, `Privacy Policy`, `Scan History`), analytics charts, local-only searchable/filterable cookie table, policy discover + analyze dashboard, and hostname-deduplicated history view.
  - Deleting history in the extension removes matching backend records via `DELETE /api/history/{id}` and, only after all backend deletes succeed, removes matching `cookielens_scan_<origin>` local cache keys and matching `latestScan` session state.

---

## 7. Error Handling & Recovery Matrix

| Failure Type | Backend Response | Frontend / Extension Behavior |
|---|---|---|
| Invalid / private / credentialed URL | `400 {"detail": "..."}` | Shows error message; buttons re-enabled; extension `analyzePrivacyPolicy()` returns early without calling backend |
| Missing policy / blank policy text | `400 {"detail": "..."}` | Extension prompts manual URL entry; web displays error |
| Groq missing key / `429` / 5xx | `200` with exact fallback text | Displays fallback explanation; never crashes UI |
| Database outage | `503 {"detail": "Database connection unavailable"}` | Displays safe error; logs class name only |
| Workflow deadline exceeded | `504 {"detail": "Analysis request timed out."}` | Extension `fetchWithTimeout` maps `504` and `AbortError` to timeout copy |
| Agent crash / recursion limit / invalid shape | `500 {"detail": "..."}` | Never returns fake `200 []` or saves history |
| Backend offline | Network `TypeError` | Extension shows `"Unable to connect to CookieLens server. Make sure the CookieLens backend is running."` |
