# CookieLens Agentic AI — Implemented Architecture

## End-to-End Multi-Agent LangGraph (`backend/workflows/end_to_end_graph.py`)

```mermaid
flowchart TD
    START([START]) --> SUP[supervisor_route]
    SUP -->|cookie_scan| DET[detect_cookies_agent]
    SUP -->|policy_discover| PDISC[policy_discover_agent]
    SUP -->|policy_analyze| PANA[policy_analyze_agent]
    SUP -->|invalid / unsupported| ERR[finalize_error]

    DET -->|cookies found| INT[intelligence_agent]
    DET -->|zero cookies / restricted| BCK[build_cookie_response]
    DET -->|fatal error| ERR
    INT --> RISK[risk_recommendation_agent]
    RISK -->|complete| VCK[verify_cookies]
    RISK -->|missing detection fields| DET
    RISK -->|missing category / party| INT
    RISK -->|error| ERR
    VCK -->|passed| BCK
    VCK -->|recompute deterministic| RISK
    VCK -->|retry explanations| INT
    VCK -->|rescan cookies| DET
    VCK -->|fatal / forbidden key| ERR
    BCK --> END1([END])

    PDISC -->|ok| END2([END])
    PDISC -->|error| ERR

    PANA -->|ok| VPOL[verify_policy]
    PANA -->|error| ERR
    VPOL -->|passed| BPOL[build_policy_response]
    VPOL -->|missing topics + budget| PADD[policy_additional_retrieve_step]
    VPOL -->|citation / summary retry| PREA[policy_reanalyze_step]
    VPOL -->|fatal error| ERR
    PADD -->|new excerpts| PREA
    PADD -->|none found| BPOL
    PREA --> VPOL
    BPOL --> END3([END])

    ERR --> END4([END])
```

## Direct Non-Agentic Routes
- `GET /api/hello` — plain-text health check (`Welcome to CookieLens!`).
- `GET /api/history` and `DELETE /api/history/{id}` — direct SQLAlchemy CRUD on `scan_history` (intentionally kept outside LLM/agent workflows).

## Security & Isolation Properties
- Every API request creates a fresh `EndToEndState` dict (zero cross-request state leakage).
- Actual cookie values, database passwords, and Groq API keys are never placed in state, traces, logs, API responses, or LLM prompts.
- Every browser operation runs inside `safe_browser_page()` (URL validation, redirect watching, `service_workers="block"`, `accept_downloads=False`, request budget, concurrency semaphore, guaranteed cleanup).
- Total execution time is bounded by `asyncio.wait_for(..., timeout=deadline_seconds)`, LangGraph `recursion_limit=24`, retry budgets, and additional-retrieval limits.

## Sanitized Example Execution Traces

### 1. Successful Cookie Scan
```json
[
  {"step": 1, "node": "supervisor", "tool": "detect_website_cookies", "decision": "delegate_cookie_scan", "status": "delegated", "retry_count": 0, "issue_count": 0},
  {"step": 2, "node": "cookie_detection_agent", "tool": "detect_website_cookies", "decision": "intelligence_agent", "status": "succeeded", "retry_count": 0, "issue_count": 0},
  {"step": 3, "node": "cookie_intelligence_agent", "tool": "classify+party+explain", "decision": "risk_recommendation_agent", "status": "completed", "retry_count": 0, "issue_count": 0},
  {"step": 4, "node": "privacy_risk_agent", "tool": "calculate_privacy_risk+recommend_cookie_action", "decision": "verify_cookies", "status": "succeeded", "retry_count": 0, "issue_count": 0},
  {"step": 5, "node": "verification_agent", "tool": "verify_cookie_analysis", "decision": "build_cookie_response", "status": "passed", "retry_count": 0, "issue_count": 0},
  {"step": 6, "node": "response_builder", "tool": "cookie_schema", "decision": "END", "status": "completed", "retry_count": 0, "issue_count": 0}
]
```

### 2. Recoverable Failure (Policy Missing Topics → Additional Retrieval → Re-Analysis → Pass)
```json
[
  {"step": 1, "node": "supervisor", "tool": "extract_privacy_policy_text", "decision": "delegate_policy_analyze", "status": "delegated", "retry_count": 0, "issue_count": 0},
  {"step": 2, "node": "privacy_policy_agent", "tool": "extract+retrieve+analyze", "decision": "verify_policy", "status": "succeeded", "retry_count": 0, "issue_count": 0},
  {"step": 3, "node": "verification_agent", "tool": "verify_policy_analysis", "decision": "policy_additional_retrieve_step", "status": "needs_more_evidence", "retry_count": 0, "issue_count": 1},
  {"step": 4, "node": "privacy_policy_agent", "tool": "retrieve_additional_chunks", "decision": "policy_reanalyze_step", "status": "succeeded", "retry_count": 0, "issue_count": 0},
  {"step": 5, "node": "privacy_policy_agent", "tool": "analyze_policy_excerpts", "decision": "verify_policy", "status": "succeeded", "retry_count": 0, "issue_count": 0},
  {"step": 6, "node": "verification_agent", "tool": "verify_policy_analysis", "decision": "build_policy_response", "status": "passed", "retry_count": 0, "issue_count": 0},
  {"step": 7, "node": "response_builder", "tool": "policy_schema", "decision": "END", "status": "completed", "retry_count": 0, "issue_count": 0}
]
```
