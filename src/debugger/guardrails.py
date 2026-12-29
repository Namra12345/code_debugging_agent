"""Upload and execution safety guardrails."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_ALLOW_EXEC = False
DEFAULT_MAX_FILE_SIZE_BYTES = 1_048_576  # 1 MB
DEFAULT_MAX_LINES = 300
DEFAULT_MAX_RETRIES = 2


class GuardrailError(ValueError):
    """Raised when an upload or operation violates a safety guardrail."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _parse_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean environment value: {raw!r}")


def _parse_positive_int(raw: str | None, *, default: int, name: str) -> int:
    if raw is None or raw.strip() == "":
        return default
    value = int(raw.strip())
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class GuardrailConfig:
    """Guardrail limits loaded from environment variables with safe defaults."""

    allow_exec: bool = DEFAULT_ALLOW_EXEC
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    max_lines: int = DEFAULT_MAX_LINES
    max_retries: int = DEFAULT_MAX_RETRIES

    @classmethod
    def from_env(cls) -> GuardrailConfig:
        """Build a GuardrailConfig from process environment variables."""
        allow_exec = _parse_bool(os.getenv("ALLOW_EXEC"), default=DEFAULT_ALLOW_EXEC)
        max_file_size_bytes = _parse_positive_int(
            os.getenv("MAX_FILE_SIZE_BYTES"),
            default=DEFAULT_MAX_FILE_SIZE_BYTES,
            name="MAX_FILE_SIZE_BYTES",
        )
        max_lines = _parse_positive_int(
            os.getenv("MAX_LINES"),
            default=DEFAULT_MAX_LINES,
            name="MAX_LINES",
        )
        raw_retries = os.getenv("MAX_RETRIES")
        if raw_retries is None or raw_retries.strip() == "":
            max_retries = DEFAULT_MAX_RETRIES
        else:
            max_retries = int(raw_retries.strip())
            if max_retries < 0 or max_retries > DEFAULT_MAX_RETRIES:
                raise ValueError(
                    f"MAX_RETRIES must be between 0 and {DEFAULT_MAX_RETRIES}, got {max_retries}"
                )

        return cls(
            allow_exec=allow_exec,
            max_file_size_bytes=max_file_size_bytes,
            max_lines=max_lines,
            max_retries=max_retries,
        )


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    """Validated UTF-8 source upload that passed all Milestone 1 guardrails."""

    filename: str | None
    text: str
    size_bytes: int
    line_count: int
    allow_exec: bool = DEFAULT_ALLOW_EXEC


def assert_exec_allowed(config: GuardrailConfig | None = None) -> None:
    """Raise GuardrailError when code execution is disabled (default in v1)."""
    cfg = config or GuardrailConfig.from_env()
    if not cfg.allow_exec:
        raise GuardrailError(
            "Executing uploaded code is disabled (ALLOW_EXEC=false).",
            code="exec_disabled",
        )


def validate_upload(
    content: bytes,
    filename: str | None = None,
    config: GuardrailConfig | None = None,
) -> ValidatedUpload:
    """Validate a single uploaded file before any secret redaction or LLM call.

    Enforces:
    - Non-empty payload
    - Size <= max_file_size_bytes (default 1 MB)
    - No binary null bytes
    - Strict UTF-8 decoding
    - Line count <= max_lines (default 300)
    """
    cfg = config or GuardrailConfig.from_env()
    size_bytes = len(content)

    if size_bytes == 0:
        raise GuardrailError("Uploaded file is empty.", code="empty_file")

    if size_bytes > cfg.max_file_size_bytes:
        raise GuardrailError(
            f"Uploaded file exceeds maximum size of {cfg.max_file_size_bytes} bytes "
            f"(got {size_bytes} bytes).",
            code="file_too_large",
        )

    if b"\x00" in content:
        raise GuardrailError(
            "Binary files are not supported; upload a single UTF-8 text file.",
            code="binary_file",
        )

    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise GuardrailError(
            "Uploaded file must be valid UTF-8 text.",
            code="invalid_utf8",
        ) from exc

    line_count = len(text.splitlines())
    if line_count > cfg.max_lines:
        raise GuardrailError(
            f"Uploaded file exceeds maximum of {cfg.max_lines} lines (got {line_count} lines).",
            code="too_many_lines",
        )

    return ValidatedUpload(
        filename=filename,
        text=text,
        size_bytes=size_bytes,
        line_count=line_count,
        allow_exec=cfg.allow_exec,
    )
