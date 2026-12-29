"""Pydantic v2 schemas for the 4 analysis artifacts and run status."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class RunStatus(StrEnum):
    """Overall status of a debugging analysis run."""

    APPROVED = "approved"
    NEEDS_REVIEW = "needs_review"
    ERROR = "error"


class Severity(StrEnum):
    """Severity rating for a logical error finding."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ValidatorVerdict(StrEnum):
    """Outcome returned by the Validator agent."""

    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LogicalError(_StrictModel):
    """Artifact 1 item: a detected logical error in the uploaded code."""

    line_range: str = Field(..., min_length=1, examples=["12-15"])
    severity: Severity
    description: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)


class CodingStandardRecommendation(_StrictModel):
    """Artifact 2 item: a coding-standard or maintainability recommendation."""

    category: str = Field(..., min_length=1, examples=["naming", "error-handling"])
    line_range: str = Field(..., min_length=1, examples=["1-4"])
    recommendation: str = Field(..., min_length=1)


class PatchArtifact(_StrictModel):
    """Artifact 3: proposed patched source code and its unified diff."""

    patched_code: str
    unified_diff: str


class ValidatorFeedback(_StrictModel):
    """Artifact 4: independent Validator assessment and retry caveats."""

    verdict: ValidatorVerdict
    retry_notes: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class RunMetadata(_StrictModel):
    """Execution metadata and export summary for a completed run."""

    run_id: str = Field(..., min_length=1)
    language: str = Field(..., min_length=1)
    status: RunStatus
    retries_used: int = Field(..., ge=0, le=2)
    redaction_count: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    latency_ms: int = Field(default=0, ge=0)
    models_used: dict[str, str] = Field(default_factory=dict)


class AnalysisReport(_StrictModel):
    """Complete analysis report containing all 4 artifacts and export metadata."""

    logical_errors: list[LogicalError] = Field(default_factory=list)
    coding_standards: list[CodingStandardRecommendation] = Field(default_factory=list)
    patch: PatchArtifact
    validator_feedback: ValidatorFeedback
    metadata: RunMetadata

    def to_export_json(self) -> str:
        """Serialize the full report as formatted JSON for export."""
        return self.model_dump_json(indent=2)

    def to_markdown(self) -> str:
        """Render the full report as Markdown for export."""
        lines: list[str] = [
            f"# Code Analysis Report (`{self.metadata.run_id}`)",
            "",
            f"- **Status:** `{self.metadata.status.value}`",
            f"- **Language:** `{self.metadata.language}`",
            f"- **Retries used:** {self.metadata.retries_used}",
            f"- **Secrets redacted:** {self.metadata.redaction_count}",
            f"- **Latency:** {self.metadata.latency_ms} ms",
        ]

        if self.metadata.models_used:
            models = ", ".join(
                f"{agent}={model}" for agent, model in self.metadata.models_used.items()
            )
            lines.append(f"- **Models used:** {models}")

        if self.metadata.warnings:
            lines.extend(["", "## Warnings", ""])
            lines.extend(f"- {warning}" for warning in self.metadata.warnings)

        lines.extend(["", "## 1. Logical Errors", ""])
        if self.logical_errors:
            for err in self.logical_errors:
                lines.append(
                    f"- **[{err.severity.value.upper()}]** Lines `{err.line_range}`: "
                    f"{err.description} — {err.reason}"
                )
        else:
            lines.append("_No logical errors reported._")

        lines.extend(["", "## 2. Coding Standards", ""])
        if self.coding_standards:
            for rec in self.coding_standards:
                lines.append(
                    f"- **{rec.category}** (lines `{rec.line_range}`): {rec.recommendation}"
                )
        else:
            lines.append("_No coding-standard recommendations reported._")

        lines.extend(
            [
                "",
                "## 3. Unified Diff",
                "",
                "```diff",
                self.patch.unified_diff,
                "```",
                "",
                "## 4. Validator Feedback",
                "",
                f"- **Verdict:** `{self.validator_feedback.verdict.value}`",
            ]
        )

        if self.validator_feedback.retry_notes:
            lines.append("- **Retry notes:**")
            lines.extend(f"  - {note}" for note in self.validator_feedback.retry_notes)

        if self.validator_feedback.caveats:
            lines.append("- **Caveats:**")
            lines.extend(f"  - {caveat}" for caveat in self.validator_feedback.caveats)

        return "\n".join(lines) + "\n"
