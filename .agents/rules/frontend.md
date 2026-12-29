---
description: Frontend rules for the React + Vite SPA
---

# Frontend Rules

- **Stack:** React with Vite (SPA). Keep dependencies minimal and lightweight—avoid heavy UI frameworks.
- **Core UI Scope (v1):**
  - Single-file upload (enforce UTF-8, max 1 MB, max 300 lines with clear inline error messages).
  - Read-only results view showing: redaction warning + count, logical errors, coding standards, unified diff / patched code, and validator verdict (`approved` vs `needs_review`).
  - Export buttons for downloading the report as JSON and Markdown.
- **API Integration:** Read the backend URL from `import.meta.env.VITE_API_URL`. Never store API keys, DB URLs, or AWS credentials in frontend code.
- **State & UX:** Show clear loading state during the synchronous `POST /debug` call and handle `429` (daily quota reached) and validation errors gracefully without crashing.