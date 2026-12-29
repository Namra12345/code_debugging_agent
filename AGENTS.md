# Project Rules — Multi-Agent Code Analysis Platform

## Non-Negotiable Constraints
- **Zero-cost stack only:** Use only free-tier LLM APIs (Gemini Flash/Flash-Lite primary; OpenRouter `:free` / Groq fallback). Never introduce paid APIs or heavy local LLM weights.
- **Lightweight local setup:** No local PostgreSQL install required. Keep code lightweight for an 8 GB RAM Windows machine.
- **Execution safety:** `ALLOW_EXEC=false` by default in v1. Never execute uploaded user code.
- **Mandatory secret redaction:** Run regex secret redaction on uploaded code *before* every outbound LLM call. Include the redaction count and warning in the report.
- **Upload guardrails:** Single UTF-8 file only, max 1 MB, max 300 lines. Reject binary or oversized files before LLM calls.
- **Bounded agent loop:** 3 agents (`Scanner`, `Fixer`, `Validator`) with `max_retries = 2`. If unresolved after 2 retries, mark status as `needs_review`.
- **Clean storage separation:** Access storage only through a `StorageRepository` interface—Neon PostgreSQL for metadata & daily quotas (3–5 uploads/day checked *before* LLM calls), AWS S3 for redacted artifacts (30-day retention), plus a local stub/mock for offline tests.
- **Secrets management:** Never hardcode credentials or paste keys into prompts. Read all keys from `.env` (gitignored).
- **Venv discipline:** Always use the project-root `.venv` (Python 3.13.5). Never touch global Python. If `.venv` is not active, stop and ask me to activate it.
- **Package approval:** Never run `pip install` without first listing the exact package names + versions compatible with Python 3.13.5 and waiting for my approval. Record approved packages in `requirements.txt`.

## Working Style
- **Plan first:** Output a short plan and list of files to touch before editing.
- **Small edits:** Keep changes scoped to the active milestone only.
- **Verify before finishing:** Run `pytest` (or `npm run build` for frontend) after changes and report the result.
- **Status tracking:** At the end of every milestone (after tests pass and before the final handoff), update `STATUS.md` in the project root with the completed milestone, exact files changed, verification/test summary, and next milestone scope. Keep `STATUS.md` concise (~20–30 lines).