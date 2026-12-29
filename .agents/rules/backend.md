---
description: Backend rules for Python, FastAPI, Pydantic v2, agents, and storage
---

# Backend Rules

- **Stack:** Python 3.11+, FastAPI, Pydantic v2, `httpx` (or provider SDKs). No local PostgreSQL install—use Neon PostgreSQL via `DATABASE_URL` or the local stub for offline tests.
- **Schemas & API:** Define strict Pydantic v2 models for all 4 artifacts (logical errors, coding standards, unified diff + patched code, validator feedback + export). Keep `POST /debug` synchronous and validate uploads before touching LLM APIs.
- **Agent & LLM Hygiene:**
  - Read model IDs and fallback lists from `.env` (`SCANNER_MODEL`, `FIXER_MODEL`, `VALIDATOR_MODEL`).
  - Always redact secrets before calling any LLM.
  - Enforce `max_retries = 2`; return `needs_review` if validation still fails.
  - Handle `429` and timeouts by falling back to the configured secondary free-tier provider.
- **Storage & Quotas:** Keep all DB/S3 calls behind a `StorageRepository` interface. Check and increment the daily quota (3–5 uploads/day + global cap) *before* making any LLM call.
- **Logging:** Emit structured JSON logs per agent step (`run_id`, `agent`, `model`, `latency_ms`, `retries`, `redaction_count`, `status`). Never log raw unredacted code or API keys.
- **Testing:** Write `pytest` tests using mocked LLM responses and the local storage stub so the test suite runs offline and fast.