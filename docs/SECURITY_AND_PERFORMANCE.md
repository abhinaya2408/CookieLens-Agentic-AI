# CookieLens Agentic AI — Security and Performance Review

**Review Date:** 2026-12-24  
**Scope:** Full `CookieLens-Agentic-Ai` codebase (56 source/config files scanned, excluding `.venv`, `.git`, `__pycache__`, `.pytest_cache`, and `tests/`).

---

## 1. Static Secret, Sink & Legacy Stack Audit

| Check | Result | Notes |
|---|---|---|
| Committed / tracked `.env` or secret files (`git ls-files`) | **0 found** | `.env` not present on disk; ignored in `.gitignore` |
| Groq API keys (`gsk_*`) | **0 hits** | Loaded via `GROQ_API_KEY` env var (`repr=False`) |
| Private keys (`-----BEGIN ... PRIVATE KEY-----`) | **0 hits** | None present |
| Hardcoded passwords / API keys / secrets | **0 hits** | `db_password` & `groq_api_key` default to `""` with `repr=False` |
| Arbitrary command/code execution (`os.system`, `subprocess`, `eval`, `exec`, `pickle`, `shell=True`) | **0 hits** | Zero command or dynamic eval sinks |
| Raw SQL statements (`SELECT ... FROM`, `INSERT`, `UPDATE`, `DELETE`) | **0 hits** | 100% parameterized SQLAlchemy ORM queries |
| Cookie value access (`cookie.value`) | **0 hits** | Values popped immediately after Playwright extraction; forbidden in `CookieLensState` |
| Frontend DOM XSS sinks (`frontend/js/*.js`) | **0 hits** | Pure `document.createElement` + `textContent` |
| Extension DOM sinks (`extension/popup.js`) | **6 reviewed — safe** | All 6 `innerHTML` templates interpolate only static strings/colours or numeric counts/percentages; all untrusted cookie/policy/LLM text uses `textContent` |
| Java / Spring Boot / React / JSX / Vite / Recharts files & runtime | **0 files / 0 hits** | Zero `.java`, `.jsx`, `.tsx`, `.jar`, `.class`, or React/Recharts runtime dependencies |
| Python dependency integrity (`pip check`) | **Pass** | `No broken requirements found.` |

---

## 2. Security Controls Checklist

- **URL validation & SSRF defense (`backend/utils/url_validation.py`):** Public `http`/`https` only; rejects embedded credentials, control chars, URLs > 2048 chars, obfuscated IPv4, IPv4-mapped IPv6, 6to4, Teredo, zone IDs, loopback, RFC 1918, link-local (`169.254.169.254`), multicast, unspecified, reserved, and CGNAT (`100.64.0.0/10`); resolves DNS and blocks if any IP is non-public.
- **Redirect & browser request guard (`backend/utils/browser_security.py`):** `service_workers="block"`, `accept_downloads=False`, `context.route("**/*")` URL validation, HTTP `3xx` `Location` redirect watching (cap `10`), post-navigation `page.url` re-validation, navigation timeout (`30000ms`), default timeout (`15000ms`), per-page request cap (`200`), and guaranteed `finally` cleanup (`page`, `context`, `browser`, `playwright`).
- **Prompt injection resistance (`backend/services/groq_client.py`):** XML-style `<untrusted_cookie_metadata>` / `<untrusted_policy_excerpts>` delimiters, closing-tag neutralization, control-character stripping, length capping, and explicit system instruction treating scraped content strictly as data.
- **Explicit agent tool permissions (`backend/agents/registry.py`, `supervisor.py`):** Least-privilege `WORKFLOW_TOOL_PERMISSIONS` per operation (`cookie_scan`, `policy_discover`, `policy_analyze`); history CRUD (`GET /api/history`, `DELETE /api/history/{id}`) stays completely outside LLM/agent workflows.
- **Bounded retries & deadlines (`backend/workflows/end_to_end_graph.py`, `backend/agents/`):** Per-request isolated `EndToEndState`, `asyncio.wait_for` total deadline (`120s` default → HTTP `504`), `recursion_limit=24` (`GraphRecursionError` caught → HTTP `500`), bounded retries on all agents and Groq (`Retry-After` clamped to `30s`).
- **Database transactions (`backend/database/session.py`, `repository.py`):** Explicit `transaction()` context manager with rollback on failure, savepoint (`begin_nested()`) recovery for concurrent duplicate inserts on `uk_website_url`, and sanitized `503` handler logging only `type(exc).__name__`.
- **Local-only access & CORS (`backend/config.py`, `backend/main.py`):** Default bind `127.0.0.1:8080`, explicit CORS allowlist (`localhost`/`127.0.0.1` ports `8080`/`5173` + strict 32-char `chrome-extension://[a-p]{32}` regex), wildcard `*` rejected, `allow_credentials=False`.
- **Safe error handling:** No stack traces, DSNs, credentials, or resolved IPs returned in API responses or logged in error handlers.

---

## 3. Performance Audit & Implemented Fix

### Implemented Fix — Groq Explanation Deduplication (`backend/agents/cookie_intelligence_agent.py`)
- **Finding:** `explain_batch()` and `retry_incomplete()` issued a separate Groq API call for every cookie entry, even when identical `(name, domain, category, party)` tuples appeared multiple times (e.g. `_ga` scoped across `/`, `/blog`, `/shop`).
- **Fix:** Grouped cookies by `(name, domain, category, party)` in both `explain_batch()` and `retry_incomplete()`, issuing **one** Groq call per unique metadata tuple and reusing the resulting explanation across all matching cookie indices.
- **Verification:** Added `test_duplicate_cookie_metadata_deduplicates_groq_calls()` in `tests/test_cookie_intelligence_agent.py` confirming 4 cookies (3 duplicate `_ga` + 1 `NID`) produce exactly **2** Groq calls with all 4 explanations populated.

### Other Performance Characteristics Reviewed
- **Groq concurrency & quota:** Bounded via `asyncio.Semaphore(max_concurrency=2)` and `max_llm_requests=25` per scan; missing API key skips retries immediately.
- **Playwright resource usage:** Shared per-event-loop `asyncio.Semaphore` (`browser_max_concurrent_contexts=2`), `200`-request page budget, bounded timeouts, and guaranteed teardown prevent zombie Chromium processes and runaway RAM growth. Note: launching a fresh Chromium browser per scan trades higher latency (~1–3s startup) for strict per-request context isolation.
- **Database pooling & queries:** `QueuePool` (`pool_size=5`, `max_overflow=10`, `pool_timeout=30`, `pool_recycle=1800`, `pool_pre_ping=True`, `utf8mb4`), unique index `uk_website_url` for O(log N) lookup/upsert, single `SELECT` for `/api/history`, and zero N+1 query patterns.

---

## 4. Unresolved Security Limitations & Public Deployment Requirements

Application-layer safeguards alone are **not sufficient** for an internet-facing deployment:

1. **DNS rebinding (TOCTOU):** DNS could resolve to a public IP during validation and switch to a private/metadata IP before Chromium connects.
2. **Post-response redirect detection:** Playwright `page.on("response")` inspects `3xx` `Location` headers after the response arrives; Chromium may briefly attempt a connection without network-level egress blocking.
3. **Browser side channels:** WebRTC, DNS prefetching, or Chromium protocol quirks may bypass application-level routing hooks.
4. **No authentication / rate limiting on FastAPI endpoints:** Acceptable for `127.0.0.1` local single-user operation; public deployment requires authentication, per-IP rate limiting, and HTTPS termination via a reverse proxy.
5. **No CSRF protection on `DELETE /api/history/{id}`:** Acceptable locally with strict CORS and `allow_credentials=False`, but add auth tokens / CSRF safeguards if exposed beyond localhost.
6. **Mandatory egress isolation for public hosting:** Run the Playwright worker in a dedicated container/VM with strict firewall/egress rules blocking RFC 1918, loopback, link-local (`169.254.169.254`), IPv6 ULA/link-local, and internal cluster CIDRs, non-root user, read-only rootfs, and no secrets mounted in the browser worker.
7. **Advisory LLM outputs:** Prompt-injection defenses reduce risk but cannot mathematically guarantee LLM compliance; cookie classification, party, risk scores, and recommendations remain strictly deterministic and are never overridden by Groq.
