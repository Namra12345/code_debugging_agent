"""Unit tests for Milestone 2: LLM router fallback and bounded 3-agent loop."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from debugger.agents import DebugOrchestrator
from debugger.guardrails import GuardrailConfig, validate_upload
from debugger.llm_router import AgentRole, LLMConfig, LLMResponse, LLMRouter, Provider
from debugger.schemas import RunStatus, ValidatorVerdict

_SCANNER_JSON = json.dumps(
    {
        "logical_errors": [
            {
                "line_range": "2-2",
                "severity": "high",
                "description": "Possible ZeroDivisionError.",
                "reason": "Denominator is not checked before division.",
            }
        ],
        "coding_standards": [
            {
                "category": "typing",
                "line_range": "1-1",
                "recommendation": "Add type annotations.",
            }
        ],
    }
)

_FIXER_JSON = json.dumps(
    {
        "patched_code": "def div(a: float, b: float) -> float:\n    if b == 0:\n        raise ValueError('b cannot be 0')\n    return a / b\n",
        "unified_diff": "",
    }
)

_VALIDATOR_APPROVED_JSON = json.dumps(
    {
        "verdict": "approved",
        "retry_notes": [],
        "caveats": [],
    }
)


def _validator_rejected_json(note: str) -> str:
    return json.dumps(
        {
            "verdict": "rejected",
            "retry_notes": [note],
            "caveats": [],
        }
    )


class _FakeRouter:
    """In-memory mock matching LLMRouter.generate signature."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[AgentRole, str, str]] = []

    def generate(
        self, role: AgentRole, system_prompt: str, user_prompt: str
    ) -> LLMResponse:
        self.calls.append((role, system_prompt, user_prompt))
        if not self._responses:
            raise AssertionError(f"Unexpected extra LLM call for role={role.value}")
        return self._responses.pop(0)


def _resp(
    text: str,
    *,
    model: str = "gemini-3.5-flash-lite",
    provider: Provider = Provider.GEMINI,
    fallback_used: bool = False,
) -> LLMResponse:
    return LLMResponse(
        text=text,
        provider=provider,
        model=model,
        fallback_used=fallback_used,
        latency_ms=12,
    )


class TestAgentOrchestrator:
    def test_happy_path_approved_on_first_try(self, caplog: pytest.LogCaptureFixture) -> None:
        upload = validate_upload(b"def div(a, b):\n    return a / b\n", filename="calc.py")
        router = _FakeRouter(
            [
                _resp(_SCANNER_JSON, model="gemini-3.5-flash-lite"),
                _resp(_FIXER_JSON, model="gemini-3.8-flash"),
                _resp(
                    _VALIDATOR_APPROVED_JSON,
                    model="openrouter/free",
                    provider=Provider.OPENROUTER,
                ),
            ]
        )
        orchestrator = DebugOrchestrator(
            router=router,  # type: ignore[arg-type]
            guardrail_config=GuardrailConfig(max_retries=2),
        )

        with caplog.at_level(logging.INFO, logger="debugger.agents"):
            report = orchestrator.run(upload, run_id="run-happy", language="python")

        assert report.metadata.status is RunStatus.APPROVED
        assert report.metadata.retries_used == 0
        assert report.validator_feedback.verdict is ValidatorVerdict.APPROVED
        assert report.patch.unified_diff.startswith("--- a/calc.py")
        assert len(router.calls) == 3

        # Verify structured JSON logs for all 3 agent steps
        log_entries = [json.loads(r.message) for r in caplog.records]
        assert len(log_entries) == 3
        required_keys = {
            "run_id",
            "agent",
            "model",
            "latency_ms",
            "retries",
            "redaction_count",
            "status",
        }
        for entry in log_entries:
            assert required_keys.issubset(entry.keys())
            assert entry["run_id"] == "run-happy"

    def test_retry_path_rejects_once_then_approves(self) -> None:
        upload = validate_upload(b"def div(a, b):\n    return a / b\n", filename="calc.py")
        router = _FakeRouter(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON),
                _resp(_validator_rejected_json("Raise ValueError instead of returning None.")),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_APPROVED_JSON),
            ]
        )
        orchestrator = DebugOrchestrator(
            router=router,  # type: ignore[arg-type]
            guardrail_config=GuardrailConfig(max_retries=2),
        )

        report = orchestrator.run(upload, run_id="run-retry", language="python")

        assert report.metadata.status is RunStatus.APPROVED
        assert report.metadata.retries_used == 1
        assert "Raise ValueError instead of returning None." in report.validator_feedback.retry_notes
        assert len(router.calls) == 5

    def test_exhausted_retries_marks_needs_review(self) -> None:
        upload = validate_upload(b"def div(a, b):\n    return a / b\n", filename="calc.py")
        router = _FakeRouter(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON),
                _resp(_validator_rejected_json("Issue on attempt 0")),
                _resp(_FIXER_JSON),
                _resp(_validator_rejected_json("Issue on attempt 1")),
                _resp(_FIXER_JSON),
                _resp(_validator_rejected_json("Issue on attempt 2")),
            ]
        )
        orchestrator = DebugOrchestrator(
            router=router,  # type: ignore[arg-type]
            guardrail_config=GuardrailConfig(max_retries=2),
        )

        report = orchestrator.run(upload, run_id="run-exhausted", language="python")

        assert report.metadata.status is RunStatus.NEEDS_REVIEW
        assert report.metadata.retries_used == 2
        assert report.validator_feedback.verdict is ValidatorVerdict.NEEDS_REVIEW
        assert len(report.validator_feedback.retry_notes) == 3
        assert len(router.calls) == 7  # 1 Scanner + 3 Fixer + 3 Validator

    def test_only_redacted_code_sent_to_llm_and_never_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw_secret = "AIza" + "SecretValue1234567890ABCD"
        raw_password = "SuperSecretPassword99!"
        code = (
            f'API_KEY = "{raw_secret}"\n'
            f'password = "{raw_password}"\n'
            "def div(a, b):\n"
            "    return a / b\n"
        ).encode("utf-8")
        upload = validate_upload(code, filename="secret.py")
        router = _FakeRouter(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_APPROVED_JSON),
            ]
        )
        orchestrator = DebugOrchestrator(
            router=router,  # type: ignore[arg-type]
            guardrail_config=GuardrailConfig(max_retries=2),
        )

        with caplog.at_level(logging.INFO, logger="debugger.agents"):
            report = orchestrator.run(upload, run_id="run-redact", language="python")

        assert report.metadata.redaction_count == 2
        assert len(report.metadata.warnings) == 1

        for _role, system_prompt, user_prompt in router.calls:
            assert raw_secret not in system_prompt
            assert raw_secret not in user_prompt
            assert raw_password not in system_prompt
            assert raw_password not in user_prompt
            assert "[REDACTED:" in user_prompt

        for record in caplog.records:
            assert raw_secret not in record.message
            assert raw_password not in record.message
            assert "def div" not in record.message


class TestLLMRouterFallback:
    def _config(self) -> LLMConfig:
        return LLMConfig(
            primary_models={
                AgentRole.SCANNER: "gemini-3.5-flash-lite",
                AgentRole.FIXER: "gemini-3.8-flash",
                AgentRole.VALIDATOR: "openrouter/free",
            },
            fallback_models={
                AgentRole.SCANNER: "openrouter/free",
                AgentRole.FIXER: "groq/llama-3.3-70b-versatile",
                AgentRole.VALIDATOR: "gemini-3.5-flash-lite",
            },
            api_keys={
                Provider.GEMINI: "fake-gemini-key",
                Provider.OPENROUTER: "fake-openrouter-key",
                Provider.GROQ: "fake-groq-key",
            },
            timeout_seconds=5.0,
        )

    def test_falls_back_on_429_rate_limit(self) -> None:
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            if request.url.host == "generativelanguage.googleapis.com":
                return httpx.Response(429, json={"error": "rate limited"})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": _SCANNER_JSON}}]},
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = LLMRouter(config=self._config(), client=client)

        result = router.generate(AgentRole.SCANNER, "sys", "user")

        assert result.fallback_used is True
        assert result.provider is Provider.OPENROUTER
        assert result.model == "openrouter/free"
        assert result.text == _SCANNER_JSON
        assert seen_hosts == [
            "generativelanguage.googleapis.com",
            "openrouter.ai",
        ]

    def test_falls_back_on_timeout(self) -> None:
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            if request.url.host == "generativelanguage.googleapis.com":
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": _FIXER_JSON}}]},
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = LLMRouter(config=self._config(), client=client)

        result = router.generate(AgentRole.FIXER, "sys", "user")

        assert result.fallback_used is True
        assert result.provider is Provider.GROQ
        assert result.model == "groq/llama-3.3-70b-versatile"
        assert seen_hosts == [
            "generativelanguage.googleapis.com",
            "api.groq.com",
        ]

    def test_falls_back_on_503_service_unavailable(self) -> None:
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            if request.url.host == "generativelanguage.googleapis.com":
                return httpx.Response(503, json={"error": "model overloaded"})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": _FIXER_JSON}}]},
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = LLMRouter(config=self._config(), client=client)

        result = router.generate(AgentRole.FIXER, "sys", "user")

        assert result.fallback_used is True
        assert result.provider is Provider.GROQ
        assert result.model == "groq/llama-3.3-70b-versatile"
        assert seen_hosts == [
            "generativelanguage.googleapis.com",
            "api.groq.com",
        ]

    def test_falls_back_on_empty_response(self) -> None:
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            if request.url.host == "openrouter.ai":
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "   "}}]},
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": _VALIDATOR_APPROVED_JSON}]}}
                    ]
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = LLMRouter(config=self._config(), client=client)

        result = router.generate(AgentRole.VALIDATOR, "sys", "user")

        assert result.fallback_used is True
        assert result.provider is Provider.GEMINI
        assert result.text == _VALIDATOR_APPROVED_JSON
        assert seen_hosts == [
            "openrouter.ai",
            "generativelanguage.googleapis.com",
        ]

    def test_falls_back_on_null_or_non_json_response(self) -> None:
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            if request.url.host == "openrouter.ai":
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "null"}}]},
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": _VALIDATOR_APPROVED_JSON}]}}
                    ]
                },
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = LLMRouter(config=self._config(), client=client)

        result = router.generate(AgentRole.VALIDATOR, "sys", "user")

        assert result.fallback_used is True
        assert result.provider is Provider.GEMINI
        assert result.text == _VALIDATOR_APPROVED_JSON
        assert seen_hosts == [
            "openrouter.ai",
            "generativelanguage.googleapis.com",
        ]

    def test_extracts_json_object_with_surrounding_prose(self) -> None:
        from debugger.agents import _extract_json_object

        raw = f"Here is the analysis:\n```json\n{_SCANNER_JSON}\n```\nDone."
        parsed = _extract_json_object(raw)
        assert "logical_errors" in parsed
        assert "coding_standards" in parsed
