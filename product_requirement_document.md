# Product Requirement Document (PRD)
## Multi-Agent Debugger Platform

**Version:** 1.0 (Local-First MVP, AWS Serverless-Ready)  
**Target Budget:** `$0.00` (Zero-Cost Free Tiers Only)  
**Local Environment:** Windows 10/11, 8 GB RAM, CPU-only (API-first inference)  
**Future Cloud Target:** AWS Serverless (`Lambda` + `API Gateway` + `S3`) + `Neon PostgreSQL`

---

## 1. Overview & Problem Statement
Developers spend significant time manually tracing, fixing, and double-checking bugs in code snippets. Single-prompt LLM debugging often misses subtle logic errors, skips coding-standard feedback, or introduces regressions without verifying its own patch.

This platform provides a **zero-cost, 3-agent debugging workflow** (**Scanner → Fixer → Validator**) orchestrated through a bounded feedback loop. Users upload a single code file (any language), receive structured logical-error findings, coding-standard recommendations, a unified diff with patched code, and independent validator feedback—with export options in both **JSON** and **Markdown**.

---

## 2. Goals & Non-Goals

### Goals (v1 MVP)
1. **Multi-Agent Loop:** Run **Scanner**, **Fixer**, and **Validator** agents with distinct prompts and cross-provider model diversity.
2. **Simple Web UI:** Clean **React (Vite SPA)** interface for single-file upload, diff review, findings inspection, and JSON/Markdown export.
3. **Production-Style Data Separation:** Use **Neon PostgreSQL** for run metadata & daily quota tracking, and **AWS S3** (behind a `StorageRepository` interface) for redacted inputs, unified diffs, and reports with **30-day retention**.
4. **Safety & Privacy First:** Mandatory **secret redaction** before outbound LLM calls; **code execution disabled** in v1.
5. **Resume-Grade Engineering:** Include **1 lightweight `pytest` golden-set suite** (5–8 buggy snippets covering schema, redaction, and retry caps) plus **structured per-agent JSON logs** (latency, retries, status, fallback usage).

### Non-Goals (Explicitly Out of Scope for v1)
- Multi-file repository indexing, RAG, or vector databases
- Untrusted code execution / sandboxing (Docker runner deferred behind a future flag)
- Heavy local LLM weights (Ollama/vLLM), local PostgreSQL, or Redis/Celery queues
- Multi-tenant auth, RBAC, or billing systems
- Paid APIs or credit-card-required cloud compute

---

## 3. Core Architecture & Decisions Summary

| Area | Locked Decision |
| :--- | :--- |
| **Frontend** | **React (Vite SPA)** |
| **Backend** | **FastAPI** (Python), synchronous `POST /analyze` for local v1 |
| **Upload Limits** | Single file, any language, **max `1 MB`**, **max `300` lines**, UTF-8 text only (reject binary files) |
| **Execution Mode** | **Synchronous** request/response for v1 (service layer decoupled for future async) |
| **Retry Policy** | Hard **`max_retries = 2`**; on exhaustion, return `status: "needs_review"` with best attempt & notes |
| **Code Execution** | **Disabled** in v1 (static/structural checks + multi-agent review only) |
| **Secret Redaction** | **Mandatory** before any outbound LLM call (mask & proceed with warning + redaction count) |
| **Persistence** | **Neon PostgreSQL** (metadata, findings summary, 3–5/day quotas) + **AWS S3** (artifacts, 30-day lifecycle) |
| **Future Deployment** | **AWS Serverless** (`Lambda` + `API Gateway` + static Vite build) |
| **Verification** | `pytest` golden-set regression suite (5–8 snippets) + structured per-agent JSON logs |

---

## 4. Multi-Agent Workflow & Model Routing

### Bounded Orchestration Loop
1. **Input Validation & Redaction:** Enforce `<= 1 MB`, `<= 300` lines, UTF-8 text only. Run regex-based secret redactor (API keys, tokens, passwords, connection strings) and record `redaction_count`.
2. **Quota Check:** Check and atomically increment `daily_quotas` in **Neon PostgreSQL** (`3–5` uploads/day per client key hash + global daily kill-switch cap).
3. **Scanner Agent (`attempt 0`):** Identifies **logical errors** and **coding-standard recommendations** with line references and severity.
4. **Fixer Agent (`attempt 0..2`):** Produces `patched_code` and a valid **unified diff** (`---`/`+++`) addressing Scanner findings and any prior Validator objections.
5. **Validator Agent (`attempt 0..2`):** Independently checks whether the fix logically resolves the errors without regressions or scope creep. Returns `approved` or `rejected` with actionable notes.
6. **Exit Condition:** Stop immediately on `approved`, or after `max_retries = 2` (returning `status: "needs_review"` with best patch/diff and Validator feedback).
7. **Persistence & Response:** Store redacted input, unified diff, and reports in **S3** (or local mock adapter during offline dev), write metadata/summary to **Neon PostgreSQL**, and return the full report.

### Free-Tier Model Allocation (Config-Driven via `.env`)
Model IDs are configured via environment variables and checked at startup so rotating free-tier rosters never break code:

| Agent | Primary Free-Tier Model | Fallback on `429` / Timeout | Env Variable |
| :--- | :--- | :--- | :--- |
| **Scanner** | **Gemini 3.5 Flash-Lite** (AI Studio free tier) | **OpenRouter `:free` router** (`openrouter/free` / Gemma 4 free) | `SCANNER_MODEL` |
| **Fixer** | **Gemini 3.8 Flash** (AI Studio free tier) | **OpenRouter free coding model** (e.g., GLM 5.3 free / Flint 1.1 free) | `FIXER_MODEL` |
| **Validator** | **OpenRouter free coding/reasoning model** (e.g., Nemotron 3.5 Super VL free / GLM 5.3 free) | **Gemini 4 Hydrogen** (AI Studio free tier) | `VALIDATOR_MODEL` |

**Quota Protection:**
- Hard per-run cap: max **7 LLM calls** (1 Scanner + up to 3 Fixer + up to 3 Validator) plus bounded fallback attempts.
- Per-call timeouts and graceful `429` backoff/fallback routing.

---

## 5. Data Model & Storage Layout

### Neon PostgreSQL (Metadata & Quotas)
- **`runs`**: `id` (UUID), `created_at`, `language`, `line_count`, `status` (`approved` | `needs_review` | `error`), `retries_used`, `redaction_count`, `s3_prefix`, `total_latency_ms`
- **`findings_summary`**: `run_id`, `logical_error_count`, `standard_rec_count`, `models_used` (JSONB)
- **`daily_quotas`**: `usage_date` (DATE), `client_key_hash` (TEXT), `uploads_used` (INT) — primary key `(usage_date, client_key_hash)`

### AWS S3 (Artifact Storage — 30-Day Lifecycle)
- `runs/{run_id}/redacted_input.txt`
- `runs/{run_id}/patch.diff`
- `runs/{run_id}/patched_code.txt`
- `runs/{run_id}/report.json`
- `runs/{run_id}/report.md`

---

## 6. API Contract & Output Artifacts

### Primary Endpoint: `POST /api/v1/analyze`
- **Request:** `multipart/form-data` with single UTF-8 file (`<= 1 MB`, `<= 300` lines).
- **Response (`200 OK` JSON):**
  1. `logical_errors`: Structured list (`line_range`, `severity`, `description`, `reason`).
  2. `coding_standards`: Structured list (`category`, `line_range`, `recommendation`).
  3. `patched_code` & `unified_diff`: Full fixed code + standard `git diff`-style patch.
  4. `validator_feedback`: Final verdict (`approved` | `needs_review`), retry notes, and caveats.
  5. `metadata`: `run_id`, `language`, `retries_used`, `redaction_count`, `warnings`, `latency_ms`, `models_used`.
- **Export Endpoints / UI Actions:** One-click download as **JSON** (`report.json`) and **Markdown** (`report.md`).

### Error Handling
- `400 Bad Request`: Binary file, invalid UTF-8, `> 1 MB`, or `> 300` lines.
- `429 Too Many Requests`: Daily upload quota exceeded (`3–5` uploads/day) or upstream free-tier exhaustion.

---

## 7. Security, Privacy & Reliability
- **Mandatory Secret Redaction:** Runs before any LLM call; reports redaction count and warning banner in UI.
- **No Code Execution:** Uploaded files are never executed or imported at runtime.
- **Minimal IAM (AWS Phase):** Lambda role scoped strictly to `s3:PutObject` and `s3:GetObject` on `runs/*` prefix.
- **Retention Hygiene:** S3 lifecycle rule automatically deletes unpinned run artifacts after **30 days**.

---

## 8. Observability & Resume Verification
1. **Structured JSON Logs:** Emit one JSON log line per agent call with `run_id`, `agent`, `attempt`, `model`, `fallback_used`, `latency_ms`, and `status`.
2. **Golden-Set Regression Suite (`pytest`):** Include **5–8 buggy snippets** covering:
   - Schema validation of Scanner / Fixer / Validator outputs
   - Secret redaction masking & warning counts
   - File-size (`> 1 MB`), line-count (`> 300`), and binary rejection
   - Retry cap enforcement (`max_retries = 2` → `needs_review`)
3. **Portfolio Artifacts:** Clean `src/` layout, architecture diagram in `README.md`, and 1 redacted sample trace (`report.md` + `patch.diff`).

---

## 9. Phased Implementation Plan (Fastest Path to Done)
- **Phase 1 — Core Pipeline & Tests (Local):** Implement FastAPI skeleton, file validator, secret redactor, 3-agent loop with config-driven models, unified diff generator, and `pytest` golden-set tests.
- **Phase 2 — Storage Layer:** Wire `StorageRepository` with **Neon PostgreSQL** (`dev` branch) + **AWS S3** (plus optional local stub for offline dev) and daily quota enforcement.
- **Phase 3 — React (Vite SPA) UI:** Build upload screen, findings tabs (Logical Errors / Coding Standards), side-by-side or unified diff viewer, Validator feedback panel, and JSON/Markdown export buttons.
- **Phase 4 — Future AWS Serverless Deployment:** Package FastAPI for **AWS Lambda + API Gateway**, deploy static Vite build, configure S3 30-day lifecycle rule, and verify IAM least-privilege policies.

---

## 10. Success Criteria
- Uploads a `<= 1 MB`, `<= 300`-line file of any language from React (Vite) and completes synchronously within bounded retries (`max_retries = 2`).
- Masks secrets before any external LLM request and displays the redaction warning/count.
- Produces all 4 artifacts (logical errors, coding standards, unified diff + patched code, validator feedback) with working **JSON** and **Markdown** exports.
- Runs cleanly on an **8 GB RAM Windows laptop** with `$0.00` spend and passes the `pytest` golden-set suite.