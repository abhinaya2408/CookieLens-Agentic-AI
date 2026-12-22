# CookieLens — Agentic AI Edition

**Understand your cookies. Know your risks. Control your privacy.**

This project converts the original **CookieLens** application (Spring Boot + React) into a **genuine Agentic AI-powered Cookie Intelligence and Privacy Assistant** built with **Python, FastAPI, LangGraph, Groq API, Playwright Python, MySQL, SQLAlchemy, HTML5/CSS3/Vanilla JavaScript, and Chrome Extension Manifest V3** — while preserving exact feature, API, database schema, and visual parity.

> **Reference Policy:** The original `../CookieLens` project is treated strictly as a read-only reference. All development, tests, dependencies, and Git history live exclusively inside `CookieLens-Agentic-Ai`.

---

## Current Status

- **Completed:**
  - **Feature 1** — Original CookieLens project analysis & parity documentation ([docs/FEATURE_PARITY.md](docs/FEATURE_PARITY.md)).
  - **Feature 2** — Python & FastAPI project initialization (`backend/main.py`, `backend/config.py`, `GET /api/hello`, strict CORS, lifespan handling, `.env.example`, `requirements.txt`, virtual environment, and automated tests).
- **Next:** Feature 3 — Deterministic cookie intelligence services (`CookieClassifier`, `CookiePartyService`, `PrivacyRiskService`, `RecommendationService`) and URL validation.

---

## Project Structure

```text
CookieLens-Agentic-Ai/
├── backend/
│   ├── main.py              # FastAPI app, CORS, lifespan, error handler, :8080 entrypoint
│   ├── config.py            # Environment-based Pydantic configuration & safe summary
│   ├── agents/              # LangGraph agents (upcoming)
│   ├── tools/               # Agent tools (upcoming)
│   ├── workflows/           # LangGraph workflows (upcoming)
│   ├── routes/              # API routes (health.py -> GET /api/hello)
│   ├── services/            # Business & AI services (upcoming)
│   ├── database/            # SQLAlchemy models & repositories (upcoming)
│   └── utils/               # Security & shared utilities (upcoming)
├── frontend/                # HTML5 + CSS3 + Vanilla JS dashboard (Feature 9)
├── extension/               # Chrome Extension Manifest V3 (Feature 10)
├── tests/                   # Pytest suite (test_config.py, test_health.py)
├── docs/
│   └── FEATURE_PARITY.md    # Complete reference analysis & migration specification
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

### 5. Run Automated Tests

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
