"""StorageRepository interface with local stub, Neon PostgreSQL, and AWS S3."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, timezone, datetime
from typing import Any, Protocol

from debugger.schemas import AnalysisReport


class QuotaExceededError(RuntimeError):
    """Raised when a client exceeds the daily upload quota."""

    def __init__(self, message: str = "Daily upload quota exceeded.") -> None:
        super().__init__(message)
        self.code = "quota_exceeded"


def hash_client_key(raw_key: str) -> str:
    """Return a SHA-256 hex digest so raw client identifiers are never stored."""
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def _normalize_prefix(s3_prefix: str) -> str:
    cleaned = s3_prefix.strip().lstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("/") else f"{cleaned}/"


def build_artifact_payloads(
    report: AnalysisReport,
    redacted_input: str,
    s3_prefix: str,
) -> dict[str, str]:
    """Build the 5 redacted artifacts stored per run under runs/<run_id>/."""
    prefix = _normalize_prefix(s3_prefix)
    return {
        f"{prefix}redacted_input.txt": redacted_input,
        f"{prefix}patch.diff": report.patch.unified_diff,
        f"{prefix}patched_code.txt": report.patch.patched_code,
        f"{prefix}report.json": report.to_export_json(),
        f"{prefix}report.md": report.to_markdown(),
    }


class StorageRepository(Protocol):
    """Abstract storage boundary for metadata, daily quotas, and redacted artifacts."""

    def check_and_increment_quota(
        self,
        client_key_hash: str,
        *,
        daily_limit: int,
        usage_date: date | None = None,
    ) -> int:
        """Atomically check and increment quota; raise QuotaExceededError if exhausted."""
        ...

    def save_run(
        self,
        report: AnalysisReport,
        redacted_input: str,
        *,
        line_count: int,
        s3_prefix: str,
    ) -> None:
        """Persist run metadata, findings summary, and redacted artifacts."""
        ...


class LocalStorageRepository:
    """Fast in-memory stub for offline pytest runs and local dev without cloud creds."""

    def __init__(self) -> None:
        self.quotas: dict[tuple[date, str], int] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.findings_summary: dict[str, dict[str, Any]] = {}
        self.artifacts: dict[str, str] = {}

    def check_and_increment_quota(
        self,
        client_key_hash: str,
        *,
        daily_limit: int,
        usage_date: date | None = None,
    ) -> int:
        if daily_limit <= 0:
            raise QuotaExceededError("Daily upload limit must be positive.")

        day = usage_date or datetime.now(timezone.utc).date()
        key = (day, client_key_hash)
        used = self.quotas.get(key, 0)
        if used >= daily_limit:
            raise QuotaExceededError(
                f"Daily upload quota reached ({used}/{daily_limit}). Try again tomorrow."
            )
        new_used = used + 1
        self.quotas[key] = new_used
        return new_used

    def save_run(
        self,
        report: AnalysisReport,
        redacted_input: str,
        *,
        line_count: int,
        s3_prefix: str,
    ) -> None:
        run_id = report.metadata.run_id
        prefix = _normalize_prefix(s3_prefix)

        self.runs[run_id] = {
            "id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "language": report.metadata.language,
            "line_count": line_count,
            "status": report.metadata.status.value,
            "retries_used": report.metadata.retries_used,
            "redaction_count": report.metadata.redaction_count,
            "s3_prefix": prefix,
            "total_latency_ms": report.metadata.latency_ms,
        }
        self.findings_summary[run_id] = {
            "run_id": run_id,
            "logical_error_count": len(report.logical_errors),
            "standard_rec_count": len(report.coding_standards),
            "models_used": dict(report.metadata.models_used),
        }
        self.artifacts.update(build_artifact_payloads(report, redacted_input, prefix))


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    language TEXT NOT NULL,
    line_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    retries_used INTEGER NOT NULL,
    redaction_count INTEGER NOT NULL,
    s3_prefix TEXT NOT NULL,
    total_latency_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS findings_summary (
    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    logical_error_count INTEGER NOT NULL,
    standard_rec_count INTEGER NOT NULL,
    models_used JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_quotas (
    usage_date DATE NOT NULL,
    client_key_hash TEXT NOT NULL,
    uploads_used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (usage_date, client_key_hash)
);
"""


class NeonS3StorageRepository:
    """Production adapter backed by Neon PostgreSQL (metadata/quotas) and AWS S3."""

    def __init__(
        self,
        *,
        database_url: str,
        s3_bucket: str,
        aws_region: str = "ap-south-1",
        s3_client: Any | None = None,
    ) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is required for NeonS3StorageRepository.")
        if not s3_bucket.strip():
            raise ValueError("AWS_S3_BUCKET is required for NeonS3StorageRepository.")

        self.database_url = database_url.strip()
        self.s3_bucket = s3_bucket.strip()
        self.aws_region = aws_region.strip() or "ap-south-1"
        self._s3_client = s3_client
        self._schema_ready = False

    def _get_s3_client(self) -> Any:
        if self._s3_client is None:
            import boto3  # Imported lazily so offline tests stay lightweight.

            self._s3_client = boto3.client("s3", region_name=self.aws_region)
        return self._s3_client

    def _connect(self) -> Any:
        import psycopg  # Imported lazily so offline tests stay lightweight.

        return psycopg.connect(self.database_url)

    def ensure_schema(self) -> None:
        """Create metadata and daily quota tables if they do not yet exist."""
        if self._schema_ready:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_SCHEMA_SQL)
            conn.commit()
        self._schema_ready = True

    def check_and_increment_quota(
        self,
        client_key_hash: str,
        *,
        daily_limit: int,
        usage_date: date | None = None,
    ) -> int:
        if daily_limit <= 0:
            raise QuotaExceededError("Daily upload limit must be positive.")

        self.ensure_schema()
        day = usage_date or datetime.now(timezone.utc).date()
        query = """
        INSERT INTO daily_quotas (usage_date, client_key_hash, uploads_used)
        VALUES (%s, %s, 1)
        ON CONFLICT (usage_date, client_key_hash)
        DO UPDATE SET uploads_used = daily_quotas.uploads_used + 1
        WHERE daily_quotas.uploads_used < %s
        RETURNING uploads_used;
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, (day, client_key_hash, daily_limit))
                row = cur.fetchone()
            conn.commit()

        if row is None:
            raise QuotaExceededError(
                f"Daily upload quota reached ({daily_limit}/{daily_limit}). Try again tomorrow."
            )
        return int(row[0])

    def save_run(
        self,
        report: AnalysisReport,
        redacted_input: str,
        *,
        line_count: int,
        s3_prefix: str,
    ) -> None:
        prefix = _normalize_prefix(s3_prefix)
        payloads = build_artifact_payloads(report, redacted_input, prefix)
        s3 = self._get_s3_client()

        for key, body in payloads.items():
            content_type = "application/json" if key.endswith(".json") else "text/plain; charset=utf-8"
            if key.endswith(".md"):
                content_type = "text/markdown; charset=utf-8"
            s3.put_object(
                Bucket=self.s3_bucket,
                Key=key,
                Body=body.encode("utf-8"),
                ContentType=content_type,
            )

        self.ensure_schema()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO runs (
                        id, language, line_count, status, retries_used,
                        redaction_count, s3_prefix, total_latency_ms
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        report.metadata.run_id,
                        report.metadata.language,
                        line_count,
                        report.metadata.status.value,
                        report.metadata.retries_used,
                        report.metadata.redaction_count,
                        prefix,
                        report.metadata.latency_ms,
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO findings_summary (
                        run_id, logical_error_count, standard_rec_count, models_used
                    )
                    VALUES (%s, %s, %s, %s::jsonb)
                    """,
                    (
                        report.metadata.run_id,
                        len(report.logical_errors),
                        len(report.coding_standards),
                        json.dumps(report.metadata.models_used),
                    ),
                )
            conn.commit()


def build_storage_from_env() -> StorageRepository:
    """Return NeonS3StorageRepository when configured, otherwise LocalStorageRepository."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    s3_bucket = os.getenv("AWS_S3_BUCKET", "").strip()
    aws_region = os.getenv("AWS_REGION", "ap-south-1").strip() or "ap-south-1"

    if database_url and s3_bucket:
        return NeonS3StorageRepository(
            database_url=database_url,
            s3_bucket=s3_bucket,
            aws_region=aws_region,
        )
    return LocalStorageRepository()
