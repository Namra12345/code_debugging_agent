"""Bounded 3-agent orchestration loop: Scanner -> Fixer -> Validator."""

from __future__ import annotations

import difflib
import json
import logging
import time
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from debugger.guardrails import GuardrailConfig, ValidatedUpload
from debugger.llm_router import AgentRole, LLMRouter
from debugger.redactor import redact_secrets
from debugger.schemas import (
    AnalysisReport,
    CodingStandardRecommendation,
    LogicalError,
    PatchArtifact,
    RunMetadata,
    RunStatus,
    ValidatorFeedback,
    ValidatorVerdict,
)

logger = logging.getLogger("debugger.agents")

_SCANNER_SYSTEM_PROMPT = (
    "You are the Scanner agent. Analyze the provided redacted code for logical errors "
    "and coding-standard recommendations. Respond strictly with valid JSON matching: "
    '{"logical_errors": [{"line_range": "...", "severity": "low|medium|high|critical", '
    '"description": "...", "reason": "..."}], "coding_standards": [{"category": "...", '
    '"line_range": "...", "recommendation": "..."}]}.'
)

_FIXER_SYSTEM_PROMPT = (
    "You are the Fixer agent. Given redacted code, Scanner findings, and any prior "
    "Validator retry notes, produce minimal corrected code and a unified diff. Respond "
    'strictly with valid JSON matching: {"patched_code": "...", "unified_diff": "..."}.'
)

_VALIDATOR_SYSTEM_PROMPT = (
    "You are the Validator agent. Independently verify whether the proposed patch fixes "
    "all logical errors without regressions or scope creep. Respond strictly with valid "
    'JSON matching: {"verdict": "approved|rejected|needs_review", "retry_notes": ["..."], '
    '"caveats": ["..."]}.'
)


class _ScannerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logical_errors: list[LogicalError] = Field(default_factory=list)
    coding_standards: list[CodingStandardRecommendation] = Field(default_factory=list)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from an LLM response, handling fences and surrounding prose."""
    text = raw_text.strip()
    if not text:
        raise ValueError("LLM returned an empty response instead of JSON.")

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(
                f"LLM response did not contain a valid JSON object (length={len(text)})."
            ) from None
        parsed = json.loads(text[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object from LLM response.")
    return parsed


def _build_unified_diff(original: str, patched: str, filename: str) -> str:
    """Generate a unified diff between original and patched source text."""
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            patched.splitlines(keepends=True),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
        )
    )


def _emit_step_log(
    *,
    run_id: str,
    agent: str,
    model: str,
    latency_ms: int,
    retries: int,
    redaction_count: int,
    status: str,
    fallback_used: bool,
) -> None:
    """Emit a structured JSON log line without raw code or API keys."""
    payload = {
        "run_id": run_id,
        "agent": agent,
        "model": model,
        "latency_ms": latency_ms,
        "retries": retries,
        "redaction_count": redaction_count,
        "status": status,
        "fallback_used": fallback_used,
    }
    logger.info(json.dumps(payload, separators=(",", ":")))


class DebugOrchestrator:
    """Orchestrates Scanner -> Fixer -> Validator with max_retries = 2."""

    def __init__(
        self,
        router: LLMRouter,
        guardrail_config: GuardrailConfig | None = None,
    ) -> None:
        self.router = router
        self.guardrail_config = guardrail_config or GuardrailConfig.from_env()

    def run(
        self,
        upload: ValidatedUpload,
        *,
        run_id: str | None = None,
        language: str = "unknown",
    ) -> AnalysisReport:
        """Redact secrets, run the bounded 3-agent loop, and return an AnalysisReport."""
        active_run_id = run_id or str(uuid.uuid4())
        filename = upload.filename or "snippet.txt"
        run_start = time.perf_counter()

        # Mandatory secret redaction BEFORE any outbound LLM call.
        redaction = redact_secrets(upload.text)
        redacted_code = redaction.redacted_text
        warnings: list[str] = [redaction.warning] if redaction.warning else []
        models_used: dict[str, str] = {}

        # Step 1: Scanner (attempt 0)
        scanner_resp = self.router.generate(
            AgentRole.SCANNER,
            _SCANNER_SYSTEM_PROMPT,
            f"Filename: {filename}\nLanguage: {language}\n\n```text\n{redacted_code}\n```",
        )
        scanner_output = _ScannerOutput.model_validate(
            _extract_json_object(scanner_resp.text)
        )
        models_used[AgentRole.SCANNER.value] = scanner_resp.model
        _emit_step_log(
            run_id=active_run_id,
            agent=AgentRole.SCANNER.value,
            model=scanner_resp.model,
            latency_ms=scanner_resp.latency_ms,
            retries=0,
            redaction_count=redaction.redaction_count,
            status="ok",
            fallback_used=scanner_resp.fallback_used,
        )

        # Steps 2 & 3: Bounded Fixer -> Validator loop (max_retries = 2)
        max_retries = self.guardrail_config.max_retries
        all_retry_notes: list[str] = []
        all_caveats: list[str] = []
        latest_patch = PatchArtifact(patched_code=redacted_code, unified_diff="")
        latest_feedback = ValidatorFeedback(verdict=ValidatorVerdict.NEEDS_REVIEW)
        final_status = RunStatus.NEEDS_REVIEW
        retries_used = 0

        findings_json = scanner_output.model_dump_json(indent=2)

        for attempt in range(max_retries + 1):
            retries_used = attempt
            fixer_prompt = (
                f"Filename: {filename}\nLanguage: {language}\n"
                f"Attempt: {attempt}\n\n"
                f"Redacted code:\n```text\n{redacted_code}\n```\n\n"
                f"Scanner findings:\n{findings_json}\n\n"
                f"Prior validator notes:\n{json.dumps(all_retry_notes)}"
            )
            fixer_resp = self.router.generate(
                AgentRole.FIXER,
                _FIXER_SYSTEM_PROMPT,
                fixer_prompt,
            )
            latest_patch = PatchArtifact.model_validate(
                _extract_json_object(fixer_resp.text)
            )
            if not latest_patch.unified_diff.strip():
                latest_patch = PatchArtifact(
                    patched_code=latest_patch.patched_code,
                    unified_diff=_build_unified_diff(
                        redacted_code, latest_patch.patched_code, filename
                    ),
                )
            models_used[AgentRole.FIXER.value] = fixer_resp.model
            _emit_step_log(
                run_id=active_run_id,
                agent=AgentRole.FIXER.value,
                model=fixer_resp.model,
                latency_ms=fixer_resp.latency_ms,
                retries=attempt,
                redaction_count=redaction.redaction_count,
                status="ok",
                fallback_used=fixer_resp.fallback_used,
            )

            validator_prompt = (
                f"Filename: {filename}\nLanguage: {language}\n"
                f"Attempt: {attempt}\n\n"
                f"Redacted original code:\n```text\n{redacted_code}\n```\n\n"
                f"Scanner findings:\n{findings_json}\n\n"
                f"Proposed patched code:\n```text\n{latest_patch.patched_code}\n```\n\n"
                f"Proposed unified diff:\n```diff\n{latest_patch.unified_diff}\n```"
            )
            validator_resp = self.router.generate(
                AgentRole.VALIDATOR,
                _VALIDATOR_SYSTEM_PROMPT,
                validator_prompt,
            )
            latest_feedback = ValidatorFeedback.model_validate(
                _extract_json_object(validator_resp.text)
            )
            all_retry_notes.extend(latest_feedback.retry_notes)
            all_caveats.extend(latest_feedback.caveats)
            models_used[AgentRole.VALIDATOR.value] = validator_resp.model
            _emit_step_log(
                run_id=active_run_id,
                agent=AgentRole.VALIDATOR.value,
                model=validator_resp.model,
                latency_ms=validator_resp.latency_ms,
                retries=attempt,
                redaction_count=redaction.redaction_count,
                status=latest_feedback.verdict.value,
                fallback_used=validator_resp.fallback_used,
            )

            if latest_feedback.verdict is ValidatorVerdict.APPROVED:
                final_status = RunStatus.APPROVED
                break

        if final_status is RunStatus.NEEDS_REVIEW:
            latest_feedback = ValidatorFeedback(
                verdict=ValidatorVerdict.NEEDS_REVIEW,
                retry_notes=all_retry_notes,
                caveats=all_caveats
                or [f"Unresolved after max_retries={max_retries}; manual review required."],
            )
        else:
            latest_feedback = ValidatorFeedback(
                verdict=ValidatorVerdict.APPROVED,
                retry_notes=all_retry_notes,
                caveats=all_caveats,
            )

        total_latency_ms = max(0, int((time.perf_counter() - run_start) * 1000))
        metadata = RunMetadata(
            run_id=active_run_id,
            language=language,
            status=final_status,
            retries_used=retries_used,
            redaction_count=redaction.redaction_count,
            warnings=warnings,
            latency_ms=total_latency_ms,
            models_used=models_used,
        )
        return AnalysisReport(
            logical_errors=scanner_output.logical_errors,
            coding_standards=scanner_output.coding_standards,
            patch=latest_patch,
            validator_feedback=latest_feedback,
            metadata=metadata,
        )
