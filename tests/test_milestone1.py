"""Unit tests for Milestone 1: schemas, upload guardrails, and secret redactor."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from debugger.guardrails import (
    DEFAULT_MAX_FILE_SIZE_BYTES,
    DEFAULT_MAX_LINES,
    GuardrailConfig,
    GuardrailError,
    assert_exec_allowed,
    validate_upload,
)
from debugger.redactor import redact_secrets
from debugger.schemas import (
    AnalysisReport,
    CodingStandardRecommendation,
    LogicalError,
    PatchArtifact,
    RunMetadata,
    RunStatus,
    Severity,
    ValidatorFeedback,
    ValidatorVerdict,
)


class TestGuardrails:
    def test_default_config_disables_execution(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ALLOW_EXEC", raising=False)
        monkeypatch.delenv("MAX_FILE_SIZE_BYTES", raising=False)
        monkeypatch.delenv("MAX_LINES", raising=False)
        monkeypatch.delenv("MAX_RETRIES", raising=False)

        cfg = GuardrailConfig.from_env()
        assert cfg.allow_exec is False
        assert cfg.max_file_size_bytes == DEFAULT_MAX_FILE_SIZE_BYTES
        assert cfg.max_lines == DEFAULT_MAX_LINES
        assert cfg.max_retries == 2

        with pytest.raises(GuardrailError) as exc_info:
            assert_exec_allowed(cfg)
        assert exc_info.value.code == "exec_disabled"

    def test_config_reads_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ALLOW_EXEC", "false")
        monkeypatch.setenv("MAX_FILE_SIZE_BYTES", "2048")
        monkeypatch.setenv("MAX_LINES", "50")
        monkeypatch.setenv("MAX_RETRIES", "1")

        cfg = GuardrailConfig.from_env()
        assert cfg.allow_exec is False
        assert cfg.max_file_size_bytes == 2048
        assert cfg.max_lines == 50
        assert cfg.max_retries == 1

    def test_rejects_empty_file(self) -> None:
        with pytest.raises(GuardrailError) as exc_info:
            validate_upload(b"", filename="empty.py")
        assert exc_info.value.code == "empty_file"

    def test_rejects_binary_file_with_null_bytes(self) -> None:
        payload = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        with pytest.raises(GuardrailError) as exc_info:
            validate_upload(payload, filename="image.png")
        assert exc_info.value.code == "binary_file"

    def test_rejects_invalid_utf8_bytes(self) -> None:
        payload = b"def f():\n    return '\xff\xfe'\n"
        with pytest.raises(GuardrailError) as exc_info:
            validate_upload(payload, filename="bad_encoding.py")
        assert exc_info.value.code == "invalid_utf8"

    def test_rejects_file_over_1mb(self) -> None:
        payload = b"a" * (DEFAULT_MAX_FILE_SIZE_BYTES + 1)
        with pytest.raises(GuardrailError) as exc_info:
            validate_upload(payload, filename="huge.txt")
        assert exc_info.value.code == "file_too_large"

    def test_accepts_file_at_exact_1mb_limit(self) -> None:
        payload = b"x" * DEFAULT_MAX_FILE_SIZE_BYTES
        result = validate_upload(payload, filename="exact.txt")
        assert result.size_bytes == DEFAULT_MAX_FILE_SIZE_BYTES
        assert result.line_count == 1
        assert result.allow_exec is False

    def test_rejects_file_over_300_lines(self) -> None:
        payload = ("\n".join(f"line_{i} = {i}" for i in range(DEFAULT_MAX_LINES + 1))).encode(
            "utf-8"
        )
        with pytest.raises(GuardrailError) as exc_info:
            validate_upload(payload, filename="long.py")
        assert exc_info.value.code == "too_many_lines"

    def test_accepts_file_at_exact_300_lines(self) -> None:
        payload = ("\n".join(f"line_{i} = {i}" for i in range(DEFAULT_MAX_LINES))).encode("utf-8")
        result = validate_upload(payload, filename="ok.py")
        assert result.line_count == DEFAULT_MAX_LINES
        assert result.filename == "ok.py"


class TestRedactor:
    def test_clean_code_has_no_redactions_or_warning(self) -> None:
        source = "def add(a: int, b: int) -> int:\n    return a + b\n"
        result = redact_secrets(source)

        assert result.redacted_text == source
        assert result.redaction_count == 0
        assert result.warning is None
        assert result.matched_categories == ()

    def test_masks_multiple_secret_types_and_reports_count(self) -> None:
        raw_gemini = "AIza" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        raw_sk = "sk-" + "1234567890abcdefghij"
        raw_db_creds = "admin:supersecretpass"
        raw_password = "MyHardcodedPassword!"
        raw_bearer = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"

        source = (
            f'GEMINI_KEY = "{raw_gemini}"\n'
            f'OTHER_KEY = "{raw_sk}"\n'
            f'DB_URL = "postgresql://{raw_db_creds}@db.example.com:5432/app"\n'
            f'password = "{raw_password}"\n'
            f'HEADER = "Authorization: Bearer {raw_bearer}"\n'
        )

        result = redact_secrets(source)

        assert raw_gemini not in result.redacted_text
        assert raw_sk not in result.redacted_text
        assert raw_db_creds not in result.redacted_text
        assert raw_password not in result.redacted_text
        assert raw_bearer not in result.redacted_text
        assert result.redaction_count == 5
        assert result.warning is not None
        assert "5" in result.warning
        assert raw_password not in result.warning

    def test_masks_private_key_block(self) -> None:
        source = (
            "KEY = '''\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEAtest\n"
            "-----END RSA PRIVATE KEY-----\n"
            "'''\n"
        )
        result = redact_secrets(source)

        assert "MIIEowIBAAKCAQEAtest" not in result.redacted_text
        assert "[REDACTED:PRIVATE_KEY]" in result.redacted_text
        assert result.redaction_count == 1
        assert result.warning is not None


class TestSchemas:
    def _sample_report(self, *, status: RunStatus = RunStatus.NEEDS_REVIEW) -> AnalysisReport:
        return AnalysisReport(
            logical_errors=[
                LogicalError(
                    line_range="2-2",
                    severity=Severity.HIGH,
                    description="Division by zero when denominator is 0.",
                    reason="Missing guard before dividing.",
                )
            ],
            coding_standards=[
                CodingStandardRecommendation(
                    category="typing",
                    line_range="1-1",
                    recommendation="Add explicit return type annotation.",
                )
            ],
            patch=PatchArtifact(
                patched_code="def div(a: float, b: float) -> float:\n    if b == 0:\n        raise ValueError('b must be non-zero')\n    return a / b\n",
                unified_diff="--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,4 @@\n",
            ),
            validator_feedback=ValidatorFeedback(
                verdict=ValidatorVerdict.NEEDS_REVIEW,
                retry_notes=["Attempt 1 still raised ZeroDivisionError."],
                caveats=["Review custom exception type with callers."],
            ),
            metadata=RunMetadata(
                run_id="run-123",
                language="python",
                status=status,
                retries_used=2,
                redaction_count=1,
                warnings=["Redacted 1 potential secret before outbound LLM analysis."],
                latency_ms=420,
                models_used={
                    "scanner": "gemini-3.5-flash-lite",
                    "fixer": "gemini-3.8-flash",
                    "validator": "openrouter/free",
                },
            ),
        )

    def test_valid_report_supports_needs_review_and_exports(self) -> None:
        report = self._sample_report(status=RunStatus.NEEDS_REVIEW)
        assert report.metadata.status is RunStatus.NEEDS_REVIEW

        exported_json = report.to_export_json()
        parsed = json.loads(exported_json)
        assert parsed["metadata"]["status"] == "needs_review"
        assert len(parsed["logical_errors"]) == 1
        assert len(parsed["coding_standards"]) == 1
        assert "unified_diff" in parsed["patch"]
        assert parsed["validator_feedback"]["verdict"] == "needs_review"

        exported_md = report.to_markdown()
        assert "# Code Analysis Report" in exported_md
        assert "## 1. Logical Errors" in exported_md
        assert "## 2. Coding Standards" in exported_md
        assert "## 3. Unified Diff" in exported_md
        assert "## 4. Validator Feedback" in exported_md
        assert "needs_review" in exported_md

    def test_rejects_extra_fields(self) -> None:
        with pytest.raises(ValidationError):
            LogicalError(
                line_range="1-2",
                severity=Severity.LOW,
                description="desc",
                reason="reason",
                unexpected="nope",  # type: ignore[call-arg]
            )

    def test_rejects_retries_over_cap(self) -> None:
        with pytest.raises(ValidationError):
            RunMetadata(
                run_id="run-999",
                language="python",
                status=RunStatus.NEEDS_REVIEW,
                retries_used=3,
            )

    def test_rejects_invalid_run_status(self) -> None:
        with pytest.raises(ValidationError):
            RunMetadata(
                run_id="run-999",
                language="python",
                status="unknown",  # type: ignore[arg-type]
                retries_used=0,
            )
