# CookieLens Agentic AI — Agent Architecture

This document describes the actual implemented LangGraph multi-agent architecture under `backend/agents/`, `backend/tools/`, and `backend/workflows/end_to_end_graph.py`.

---

## 1. High-Level Graph Structure

```text
                                 [START]
                                    |
                                    v
                           [supervisor_route]
                     (validate op + target URL +
                      least-privilege allowlist)
               /                 |                 \               \
              v                  v                  v               v
   [detect_cookies_agent] [policy_discover_agent] [policy_analyze_agent] [finalize_error]
         |         |            |         |             |         |            |
   cookies>0    0/err          ok        err           ok        err           v
      |           |             |         |             |         |          [END]
      v           +->[build_    v         +->[err]      v         +->[err]
[intelligence_    |   cookie_  [END]              [verify_policy]
    agent]        |  response]                    /     |      \
      |           |                              v      |       v
      v           +->[err]               [build_policy_ |  [policy_additional_
[risk_recommendation_                     response]     |   retrieve_step]
    agent]                                   |          |    /        \
   /   |   \                                 v          |  new      none
  v    v    v                              [END]        |   |         |
[verify_cookies]  (or retry detect/intel/err)           v   v         +->[build_policy_
  /    |    \                                 [policy_reanalyze_step]      response]
 v     v     v                                          |
[build_cookie_response] (or retry/err)                  +--> [verify_policy]
        |
        v
      [END]
```

*(Non-agentic routes `GET /api/hello`, `GET /api/history`, and `DELETE /api/history/{id}` bypass LangGraph and execute directly.)*

---

## 2. Typed Tool Registry & Permissions (`backend/agents/registry.py`)

All tools are registered as typed LangChain/LangGraph `StructuredTool` instances with Pydantic input schemas. Every call passes through `CookieLensToolRegistry.execute_tool(operation, tool_name, arguments)`, which enforces `WORKFLOW_TOOL_PERMISSIONS` before invocation:

| Operation | Permitted Tools |
|---|---|
| `cookie_scan` | `detect_website_cookies`, `classify_cookie`, `identify_cookie_party`, `calculate_privacy_risk`, `recommend_cookie_action`, `explain_cookie_metadata` |
| `policy_discover` | `discover_privacy_policy` |
| `policy_analyze` | `extract_privacy_policy_text`, `retrieve_policy_excerpts`, `analyze_policy_excerpts` |

**Explicit Exclusions:**
- History CRUD (`GET /api/history`, `DELETE /api/history/{id}`) is never exposed as an agent tool.
- No shell execution tool, filesystem tool, or arbitrary SQL tool exists.
- Cross-operation calls (e.g., `cookie_scan` invoking `extract_privacy_policy_text`) raise `ToolPermissionError`.

---

## 3. Specialized Components & Responsibilities

### Supervisor (`supervisor_route`, `backend/agents/supervisor.py`)
- Validates `operation` against `VALID_OPERATIONS` (`cookie_scan`, `policy_discover`, `policy_analyze`).
- Validates target URL via `validate_agent_target_url()` before launching any browser or agent.
- Delegates strictly to the allowed workflow entry (`delegate_cookie_scan`, `delegate_policy_discover`, `delegate_policy_analyze`) or `finalize_error`.
- `CookieLensSupervisor` supports validated structured JSON recovery decisions (`SupervisorDecision`) with deterministic fallback routing when Groq is unavailable or returns invalid JSON.

### Cookie Detection Agent (`backend/agents/cookie_detection_agent.py`)
- Runs an **Observe -> Decide -> Act -> Evaluate** cycle wrapping `detect_website_cookies`.
- Handles successful scans, zero observed cookies (honest limitation note — never claims the site uses no cookies), redirects, slow-loading pages, timeouts, temporary browser failures, and access/CAPTCHA restrictions (never attempts bypass).
- Retries only transient failures within `max_retries` and total execution deadline.
- Immediately strips cookie `value` fields before placing metadata into state.

### Cookie Intelligence Agent (`backend/agents/cookie_intelligence_agent.py`)
- Executes deterministic `classify_cookie` and `identify_cookie_party` (exact original Java rules).
- Calls `explain_cookie_metadata` (Groq, metadata only: `name`, `domain`, `category`, `party`).
- **Deduplicates identical `(name, domain, category, party)` tuples** in both initial and retry passes so duplicate cookies across paths trigger only one Groq request.
- Bounds concurrency (`max_concurrency=2`), retries (`max_retries=1`), and total request budget (`max_llm_requests=25`).
- Appends uncertainty wording for `Unknown` cookies when the LLM returns a summary lacking uncertainty markers.
- Skips retries immediately on missing AI configuration (`AI configuration is missing.`).

### Privacy Risk & Recommendation Agent (`backend/agents/privacy_risk_agent.py`)
- Purely deterministic (**zero LLM calls**).
- Executes `calculate_privacy_risk` and `recommend_cookie_action` using exact original Java weights, thresholds, precedence, and reason strings.
- Validates score range (`0..100`), risk level thresholds, and required fields.
- Routes missing upstream fields back to `cookie_detection`, `cookie_classification`, or `cookie_party` rather than fabricating values.

### Privacy Policy Agent (`backend/agents/privacy_policy_agent.py`)
- **Discovery mode:** Calls `discover_privacy_policy` and returns `{"policyUrl": "..."}`.
- **Analysis mode:** Calls `extract_privacy_policy_text` -> baseline `retrieve_policy_excerpts` (`1000` char chunks, `150` overlap, 13 keywords, top `6`) -> `build_policy_context` -> `analyze_policy_excerpts`.
- Evaluates topic coverage (`evaluate_topic_coverage`). When topics are missing and retrieval budget remains, runs bounded `retrieve_additional_chunks()` using targeted keywords (`targeted_keywords_for_topics`) and re-analyzes once.
- Treats extracted policy text strictly as untrusted data inside `<untrusted_policy_excerpts>` XML boundaries.

### Verification Agent (`backend/agents/verification_agent.py`)
- **Cookie verification (`verify_cookie_analysis_results`):** Checks required fields, valid category/party enums, recomputes deterministic `riskScore`/`riskLevel`/`recommendation`/`recommendationReason` parity, flags missing AI explanations, and rejects any forbidden/value key.
- **Policy verification (`verify_policy_analysis_results`):** Checks valid `policyUrl`, non-empty text/evidence, excerpt citation bounds, missing privacy topics, and heuristic unsupported-claim warnings.
- Returns deterministic routing decisions: pass -> finalize, recoverable failure -> targeted corrective step (bounded by `retry_count < max_retries` and `additional_retrievals < max_additional_retrievals`), or fatal failure -> `finalize_error`.

---

## 4. State Schema & Isolation (`EndToEndState`)

Every call to `AgenticOrchestrator.execute()` constructs a brand-new `EndToEndState` dict (no shared mutable global state across requests). Key fields:
- Routing & budgets: `operation`, `website_url`, `policy_url`, `final_url`, `selected_action`, `next_route`, `step_count`, `retry_count`, `max_retries`, `additional_retrievals`, `max_additional_retrievals`.
- Cookie path: `detected_cookies`, `enriched_cookies`, `scored_cookies`.
- Policy path: `policy_text`, `policy_total_characters`, `policy_evidence`, `policy_context`, `policy_analysis`, `missing_topics`.
- Outputs & observability: `errors`, `warnings`, `traces` (`ExecutionTraceEntry` — step, node, tool, decision, status, retry_count, issue_count), `final_response`, `terminated_reason`.

Never stored in state or traces: cookie `value`, `DB_PASSWORD`, `GROQ_API_KEY`, raw private reasoning, or SQL strings.

---

## 5. Termination Conditions

A workflow terminates strictly via one of:
1. `completed` — valid cookie array, `{"policyUrl": ...}`, or 5-key policy object produced (possibly with non-fatal `warnings` on degraded fallback explanations or sparse policy evidence).
2. `unsupported_operation` / `invalid_url` — rejected by `supervisor_route`.
3. `cookie_detection_failed` / `risk_analysis_failed` / `policy_discovery_failed` / `policy_analysis_failed` / `verification_failed` — unrecoverable failure or exhausted retries routed to `finalize_error`.
4. `deadline_exceeded` — `asyncio.wait_for` timeout (`120.0s` default) -> HTTP `504`.
5. `recursion_limit_exceeded` — LangGraph `recursion_limit=24` reached -> HTTP `500`.
6. `workflow_error` — unexpected exception caught safely at orchestrator boundary -> HTTP `500` (logs class name only).
