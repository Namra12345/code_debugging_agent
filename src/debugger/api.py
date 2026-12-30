"""FastAPI application exposing GET /health and synchronous POST /debug."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from debugger.agents import DebugOrchestrator
from debugger.guardrails import GuardrailConfig, GuardrailError, validate_upload
from debugger.llm_router import LLMRouter, LLMRouterError
from debugger.redactor import redact_secrets
from debugger.schemas import AnalysisReport
from debugger.storage import (
    QuotaExceededError,
    StorageRepository,
    build_storage_from_env,
    hash_client_key,
)

load_dotenv(override=False)

DEFAULT_DAILY_UPLOAD_LIMIT = 5
DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)

_EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".sql": "sql",
    ".sh": "bash",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
}


def _infer_language(filename: str | None, explicit_language: str | None) -> str:
    if explicit_language and explicit_language.strip():
        return explicit_language.strip().lower()
    if not filename:
        return "unknown"
    return _EXTENSION_LANGUAGE_MAP.get(Path(filename).suffix.lower(), "unknown")


def _get_daily_limit_from_env() -> int:
    raw = os.getenv("DAILY_UPLOAD_LIMIT", "").strip()
    if not raw:
        return DEFAULT_DAILY_UPLOAD_LIMIT
    limit = int(raw)
    if limit <= 0:
        raise ValueError(f"DAILY_UPLOAD_LIMIT must be positive, got {limit}")
    return limit


def _get_cors_origins_from_env() -> list[str]:
    raw = os.getenv("CORS_ORIGINS", "").strip()
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(
    *,
    storage: StorageRepository | None = None,
    router: LLMRouter | None = None,
    guardrail_config: GuardrailConfig | None = None,
    daily_upload_limit: int | None = None,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    """Create and configure the FastAPI debugging application."""
    cfg = guardrail_config or GuardrailConfig.from_env()
    active_storage = storage or build_storage_from_env()
    active_router = router or LLMRouter()
    active_daily_limit = (
        daily_upload_limit if daily_upload_limit is not None else _get_daily_limit_from_env()
    )
    active_cors_origins = (
        cors_origins if cors_origins is not None else _get_cors_origins_from_env()
    )

    api = FastAPI(
        title="Multi-Agent Code Analysis Platform",
        version="0.1.0",
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=active_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Client-Id"],
    )

    @api.get("/health")
    def health() -> dict[str, object]:
        """Service health endpoint."""
        return {
            "status": "ok",
            "allow_exec": cfg.allow_exec,
        }

    @api.post("/debug", response_model=AnalysisReport)
    async def debug_code(
        request: Request,
        file: UploadFile = File(...),
        language: str | None = Form(default=None),
    ) -> AnalysisReport:
        """Validate upload, redact secrets, enforce quota, run 3-agent loop, save artifacts."""
        content = await file.read()

        # 1. Enforce upload guardrails before quota/redaction/LLM calls.
        try:
            upload = validate_upload(content, filename=file.filename, config=cfg)
        except GuardrailError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

        # 2. Mandatory secret redaction before persistence or any LLM call.
        redaction = redact_secrets(upload.text)

        # 3. Check and increment daily quota BEFORE making any outbound LLM call.
        raw_client_key = request.headers.get("x-client-id") or (
            request.client.host if request.client else "anonymous"
        )
        client_key_hash = hash_client_key(raw_client_key)
        try:
            active_storage.check_and_increment_quota(
                client_key_hash,
                daily_limit=active_daily_limit,
            )
        except QuotaExceededError as exc:
            raise HTTPException(
                status_code=429,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

        # 4. Run bounded 3-agent loop (Scanner -> Fixer -> Validator).
        run_id = str(uuid.uuid4())
        detected_language = _infer_language(file.filename, language)
        orchestrator = DebugOrchestrator(router=active_router, guardrail_config=cfg)
        try:
            report = orchestrator.run(
                upload,
                run_id=run_id,
                language=detected_language,
            )
        except LLMRouterError as exc:
            raise HTTPException(
                status_code=502,
                detail={"code": "llm_error", "message": str(exc)},
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "agent_output_error",
                    "message": f"Agent output failed validation ({type(exc).__name__}): {exc}",
                },
            ) from exc

        # 5. Persist metadata and redacted artifacts via StorageRepository.
        s3_prefix = f"runs/{run_id}/"
        try:
            active_storage.save_run(
                report,
                redaction.redacted_text,
                line_count=upload.line_count,
                s3_prefix=s3_prefix,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "storage_error",
                    "message": f"Failed to persist run artifacts ({type(exc).__name__}): {exc}",
                },
            ) from exc

        return report

    return api


app = create_app()
