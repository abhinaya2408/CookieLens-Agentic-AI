# CookieLens — Agentic AI Edition

**Understand your cookies. Know your risks. Control your privacy.**

This project converts the original **CookieLens** application (Spring Boot + React) into a **genuine Agentic AI-powered Cookie Intelligence and Privacy Assistant** built with **Python, FastAPI, LangGraph, Groq API, Playwright Python, MySQL, SQLAlchemy, HTML5/CSS3/Vanilla JavaScript, and Chrome Extension Manifest V3** — while preserving exact feature, API, database schema, and visual parity.

> **Reference Policy:** The original `../CookieLens` project is treated strictly as a read-only reference. All development, tests, dependencies, and Git history live exclusively inside `CookieLens-Agentic-Ai`.

---

## Current Status

- **Completed:** Feature 1 — Original CookieLens project analysis & parity documentation ([docs/FEATURE_PARITY.md](docs/FEATURE_PARITY.md)).
- **Next:** Feature 2 — Project foundation, configuration, security (`UrlValidator`), virtual environment, and FastAPI connectivity endpoint.

*(No runtime code has been implemented or tested yet.)*

---

## Target Technology Stack

| Layer | Technology |
|---|---|
| Backend Framework | Python 3.11+, FastAPI |
| Agentic Orchestration | LangGraph |
| LLM Provider | Groq API (default model `openai/gpt-oss-20b`) |
| Browser Automation | Playwright Python (Chromium) |
| Database & ORM | MySQL (`cookielens` / `cookielens_test`), SQLAlchemy |
| RAG Pipeline | Policy discovery, text extraction, chunking, keyword retrieval |
| Web Frontend | HTML5, CSS3, Vanilla JavaScript (no React / JSX) |
| Browser Extension | Chrome Extension Manifest V3 |
| Testing | Pytest |
| Version Control | Git & GitHub |

---

## Proposed Project Structure

```text
CookieLens-Agentic-Ai/
├── app/
│   ├── main.py              # FastAPI app, CORS, error handlers, static web mount (:8080)
│   ├── core/                # config.py, security.py (UrlValidator), logging.py
│   ├── api/                 # routes/{cookies,policy,history}.py, dependencies.py
│   ├── schemas/             # Pydantic v2 camelCase response schemas
│   ├── db/                  # SQLAlchemy session, ScanHistory model, repository
│   ├── services/            # Deterministic classifier, party, risk, recommendation,
│   │                        # Playwright browser/policy tools, RAG retrieval, Groq client
│   └── agents/              # LangGraph state, tools, Supervisor, Cookie Detection,
│                            # Cookie Intelligence, Privacy Risk, Policy & Verification agents
├── web/                     # HTML5 + CSS3 + Vanilla JS dashboard (replaces React)
├── extension/               # Chrome Extension Manifest V3 + unmodified icons
├── tests/                   # Pytest unit, agent workflow & API integration tests
├── docs/
│   └── FEATURE_PARITY.md    # Complete reference analysis & migration specification
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Documentation

- [Feature Parity & Migration Specification](docs/FEATURE_PARITY.md) — full inventory of original features, APIs, business rules, database schema, visual assets, extension storage keys, known quirks, security concerns, and migration checklist.

---

## Security Principles

- No hardcoded API keys or database passwords (environment variables / `.env` only).
- Cookie **values** are never returned in API responses, logged, or sent to the LLM.
- Strict URL validation & private-network blocking before navigation, on redirects, and on browser requests.
- External website content and privacy policies are treated as untrusted data to resist prompt injection.
- Separate test database (`cookielens_test`) for automated testing.
