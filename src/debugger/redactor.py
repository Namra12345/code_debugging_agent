"""Regex-based secret redactor run before every outbound LLM call."""

from __future__ import annotations

import re
from dataclasses import dataclass

_REDACTED_MARKER = "[REDACTED:"


@dataclass(frozen=True, slots=True)
class _SecretPattern:
    category: str
    pattern: re.Pattern[str]
    mode: str = "full"  # "full" | "prefix" | "connection_string" | "assignment"


_PATTERNS: tuple[_SecretPattern, ...] = (
    _SecretPattern(
        category="PRIVATE_KEY",
        pattern=re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
            r"-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
    ),
    _SecretPattern(
        category="CONNECTION_STRING",
        pattern=re.compile(
            r"\b(?P<scheme>(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?|https?|ftp)://)"
            r"(?P<creds>[^:\s/@'\"\\]+:[^@\s/'\"\\]+)@"
        ),
        mode="connection_string",
    ),
    _SecretPattern(
        category="AWS_ACCESS_KEY",
        pattern=re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    _SecretPattern(
        category="GEMINI_API_KEY",
        pattern=re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    ),
    _SecretPattern(
        category="OPENAI_OR_SK_KEY",
        pattern=re.compile(r"\bsk-(?:proj-|ant-api\d+-)?[A-Za-z0-9_-]{16,}\b"),
    ),
    _SecretPattern(
        category="GITHUB_TOKEN",
        pattern=re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    ),
    _SecretPattern(
        category="SLACK_TOKEN",
        pattern=re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ),
    _SecretPattern(
        category="BEARER_TOKEN",
        pattern=re.compile(r"(?i)(?P<prefix>\bBearer\s+)[A-Za-z0-9._~+/-]{16,}=*"),
        mode="prefix",
    ),
    _SecretPattern(
        category="SECRET_ASSIGNMENT",
        pattern=re.compile(
            r"(?i)(?P<key>\b(?:api[_-]?key|secret(?:[_-]?key)?|passw(?:or)?d|"
            r"access[_-]?token|auth[_-]?token|client[_-]?secret)\b)"
            r"(?P<sep>\s*[:=]\s*)"
            r"(?P<quote>[\"']?)(?P<value>[^\"'\s,;]+)(?P=quote)"
        ),
        mode="assignment",
    ),
)


@dataclass(frozen=True, slots=True)
class RedactionResult:
    """Output of secret redaction prior to outbound LLM calls."""

    redacted_text: str
    redaction_count: int
    warning: str | None
    matched_categories: tuple[str, ...] = ()


def redact_secrets(text: str) -> RedactionResult:
    """Mask common secrets in source text and return count plus optional warning."""
    redacted = text
    total_count = 0
    matched: list[str] = []

    for entry in _PATTERNS:
        token = f"[REDACTED:{entry.category}]"
        category_count = 0

        if entry.mode == "full":
            redacted, category_count = entry.pattern.subn(token, redacted)
        elif entry.mode == "prefix":

            def _replace_prefix(match: re.Match[str], _token: str = token) -> str:
                nonlocal category_count
                category_count += 1
                return f"{match.group('prefix')}{_token}"

            redacted = entry.pattern.sub(_replace_prefix, redacted)
        elif entry.mode == "connection_string":

            def _replace_conn(match: re.Match[str], _token: str = token) -> str:
                nonlocal category_count
                creds = match.group("creds")
                if creds.startswith(_REDACTED_MARKER):
                    return match.group(0)
                category_count += 1
                return f"{match.group('scheme')}{_token}@"

            redacted = entry.pattern.sub(_replace_conn, redacted)
        elif entry.mode == "assignment":

            def _replace_assignment(match: re.Match[str], _token: str = token) -> str:
                nonlocal category_count
                value = match.group("value")
                if value.startswith(_REDACTED_MARKER):
                    return match.group(0)
                category_count += 1
                quote = match.group("quote")
                return f"{match.group('key')}{match.group('sep')}{quote}{_token}{quote}"

            redacted = entry.pattern.sub(_replace_assignment, redacted)

        if category_count > 0:
            total_count += category_count
            matched.append(entry.category)

    warning: str | None = None
    if total_count > 0:
        categories = ", ".join(matched)
        plural = "secret" if total_count == 1 else "secrets"
        warning = (
            f"Redacted {total_count} potential {plural} ({categories}) "
            "before outbound LLM analysis."
        )

    return RedactionResult(
        redacted_text=redacted,
        redaction_count=total_count,
        warning=warning,
        matched_categories=tuple(matched),
    )
