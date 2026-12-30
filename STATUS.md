# Project Status — Multi-Agent Code Analysis Platform

## Current Milestone
- **Status:** Milestone 4 completed — full local MVP ready for end-to-end integration

## Completed Milestones & Files
- **Milestone 1:** `src/debugger/__init__.py`, `schemas.py` (strict Pydantic v2 4-artifact models + `needs_review` + JSON/MD exports), `guardrails.py` (`ALLOW_EXEC=false`, UTF-8, `<= 1 MB`, `<= 300` lines), `redactor.py` (regex secret masking), `tests/test_milestone1.py`.
- **Milestone 2:** `src/debugger/llm_router.py` (free-tier Gemini/OpenRouter/Groq router + `429`/timeout fallback), `src/debugger/agents.py` (bounded 3-agent loop, `max_retries = 2`, `needs_review`, structured JSON logs), `tests/test_milestone2.py`.
- **Milestone 3:** `src/debugger/storage.py` (`StorageRepository`, `LocalStorageRepository`, `NeonS3StorageRepository`), `src/debugger/api.py` (FastAPI `GET /health`, synchronous `POST /debug`, `CORSMiddleware` for local Vite dev), `tests/test_milestone3.py`.
- **Milestone 4 (`frontend/`):**
  - `package.json`, `vite.config.js`, `index.html`, `.env.example` (`VITE_API_URL=http://127.0.0.1:8000`).
  - `src/main.jsx`, `src/App.jsx`, `src/styles.css` — lightweight React + Vite SPA with zero heavy UI frameworks.
  - `src/lib/validation.js`, `api.js`, `export.js` — client-side guardrails, `POST /debug` integration with `429`/network error handling, JSON/Markdown download helpers.
  - `src/components/FileUpload.jsx`, `ResultsView.jsx` — single-file upload, loading state, verdict badge (`approved`/`needs_review`), redaction warning + count, findings tabs, unified diff/patched code toggle, export buttons.

## Verification Results
- **Backend:** `.venv\Scripts\pytest.exe -q` → `32 passed, 1 warning in 1.00s` (Python `3.13.5`)
- **Frontend:** `npm run build` (in `frontend/`) → `✓ built in 1.93s` (0 vulnerabilities; `dist/assets/index-*.js` `73.45 kB` gzip)
- **Backend packages (`requirements.txt`):** `pydantic==2.14.4`, `httpx==0.29.0`, `fastapi==0.170.4`, `uvicorn==0.58.0`, `python-multipart==0.0.37`, `python-dotenv==1.2.5`, `boto3==1.45.10`, `psycopg[binary]==3.3.11`, `pytest==8.4.2`
- **Frontend packages (`frontend/package.json`):** `react@^19.1.0`, `react-dom@^19.1.0`, `vite@^6.3.5`, `@vitejs/plugin-react@^4.5.0`

## Active Environment & Constraints
- `ALLOW_EXEC=false`; `.env` and `.venv/` gitignored; zero-cost free-tier APIs only; package installs require explicit approval

## Resolved Issues
- **Neon `UndefinedTable` (`daily_quotas`):** Added lazy idempotent `ensure_schema()` call in `NeonS3StorageRepository` (`src/debugger/storage.py`) before first quota/save query.
- **`.gitignore` hiding `frontend/src/lib/`:** Added `!frontend/src/lib/` exception to override Python's `lib/` rule and committed the 3 helper files.
- **Gemini `HTTP 503` on `FIXER_MODEL`:** Extended `src/debugger/llm_router.py` fallback trigger to include transient `500`/`502`/`503`/`504` responses (tested in `tests/test_milestone2.py`).
- **Unhandled 500s masked as browser `Network Error`:** Verified `src/debugger/storage.py` SQL columns match 100%; wrapped `orchestrator.run()` and `save_run()` in `src/debugger/api.py` with `HTTPException` so CORS headers stay intact and real errors surface in the UI.
- **LLM `JSONDecodeError` (empty/prose-wrapped response):** Made `src/debugger/llm_router.py` fall back on empty LLM text and hardened `_extract_json_object()` in `src/debugger/agents.py` to strip fences/surrounding prose (tested in `tests/test_milestone2.py`).
- **AWS S3 `AccessDenied` on `PutObject`:** Added minimal inline IAM policy (`s3:PutObject`, `s3:GetObject` on `arn:aws:s3:::code-debugger-np/runs/*`) to `code-debugger-s3-user`.
- **LLM non-JSON `"null"` response (`length=4`):** Extended `src/debugger/llm_router.py` to trigger fallback when response is empty, `"null"`/`"none"`, or contains no `{` (tested in `tests/test_milestone2.py`).

## Next Milestone Scope
- **Integration & Polish:** Add CORS middleware to `src/debugger/api.py` for local browser dev, run live end-to-end check with free-tier keys + Neon/S3 (optional), and prepare `README.md` / AWS Serverless packaging.
