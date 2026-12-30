"""Unit and integration tests for Milestone 3: storage, quotas, and FastAPI API."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from debugger.api import create_app
from debugger.guardrails import DEFAULT_MAX_FILE_SIZE_BYTES, DEFAULT_MAX_LINES, GuardrailConfig
from debugger.llm_router import AgentRole, LLMResponse, Provider
from debugger.storage import LocalStorageRepository

_SCANNER_JSON = json.dumps(
    {
        "logical_errors": [
            {
                "line_range": "2-2",
                "severity": "high",
                "description": "Possible ZeroDivisionError.",
                "reason": "Denominator is unchecked.",
            }
        ],
        "coding_standards": [
            {
                "category": "typing",
                "line_range": "1-1",
                "recommendation": "Add parameter and return type hints.",
            }
        ],
    }
)

_FIXER_JSON = json.dumps(
    {
        "patched_code": "def div(a: float, b: float) -> float:\n    if b == 0:\n        raise ValueError('b cannot be 0')\n    return a / b\n",
        "unified_diff": "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,4 @@\n",
    }
)

_VALIDATOR_APPROVED_JSON = json.dumps(
    {"verdict": "approved", "retry_notes": [], "caveats": []}
)

_VALIDATOR_REJECTED_JSON = json.dumps(
    {"verdict": "rejected", "retry_notes": ["Still missing edge case."], "caveats": []}
)


class _MockRouter:
    """Offline mock matching LLMRouter.generate."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.call_count = 0

    def generate(
        self, role: AgentRole, system_prompt: str, user_prompt: str
    ) -> LLMResponse:
        self.call_count += 1
        if not self._responses:
            raise AssertionError(f"Unexpected LLM call #{self.call_count} for {role.value}")
        return self._responses.pop(0)


def _resp(text: str, model: str = "gemini-3.5-flash-lite") -> LLMResponse:
    return LLMResponse(
        text=text,
        provider=Provider.GEMINI,
        model=model,
        fallback_used=False,
        latency_ms=10,
    )


def _build_client(
    responses: list[LLMResponse],
    *,
    daily_limit: int = 5,
) -> tuple[TestClient, LocalStorageRepository, _MockRouter]:
    storage = LocalStorageRepository()
    router = _MockRouter(responses)
    app = create_app(
        storage=storage,
        router=router,  # type: ignore[arg-type]
        guardrail_config=GuardrailConfig(max_retries=2),
        daily_upload_limit=daily_limit,
    )
    return TestClient(app), storage, router


class TestHealthEndpoint:
    def test_health_returns_200_and_allow_exec_false(self) -> None:
        client, _storage, _router = _build_client([])
        res = client.get("/health")
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "allow_exec": False}

    def test_cors_allows_local_vite_origin(self) -> None:
        client, _storage, _router = _build_client([])
        res = client.options(
            "/debug",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"


class TestDebugEndpoint:
    def test_happy_path_approved_and_persists_redacted_artifacts(self) -> None:
        raw_secret = "AIza" + "SecretKeyForMilestone3Test123"
        raw_password = "MyTopSecretPassword!"
        source = (
            f'API_KEY = "{raw_secret}"\n'
            f'password = "{raw_password}"\n'
            "def div(a, b):\n"
            "    return a / b\n"
        ).encode("utf-8")

        client, storage, router = _build_client(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON, model="gemini-3.8-flash"),
                _resp(_VALIDATOR_APPROVED_JSON, model="openrouter/free"),
            ]
        )

        res = client.post(
            "/debug",
            files={"file": ("calc.py", source, "text/x-python")},
            headers={"X-Client-Id": "test-user-1"},
        )

        assert res.status_code == 200
        body = res.json()
        run_id = body["metadata"]["run_id"]
        assert body["metadata"]["status"] == "approved"
        assert body["metadata"]["language"] == "python"
        assert body["metadata"]["redaction_count"] == 2
        assert router.call_count == 3

        # Verify all 5 expected S3-style artifacts were persisted under runs/<run_id>/
        expected_keys = {
            f"runs/{run_id}/redacted_input.txt",
            f"runs/{run_id}/patch.diff",
            f"runs/{run_id}/patched_code.txt",
            f"runs/{run_id}/report.json",
            f"runs/{run_id}/report.md",
        }
        assert expected_keys == set(storage.artifacts.keys())

        # Verify no raw secret leaked into ANY stored artifact or metadata record
        for artifact_key, artifact_body in storage.artifacts.items():
            assert raw_secret not in artifact_body, f"Raw secret leaked in {artifact_key}"
            assert raw_password not in artifact_body, f"Raw password leaked in {artifact_key}"
        assert "[REDACTED:" in storage.artifacts[f"runs/{run_id}/redacted_input.txt"]

        assert run_id in storage.runs
        assert storage.runs[run_id]["status"] == "approved"
        assert storage.findings_summary[run_id]["logical_error_count"] == 1

    def test_exhausted_retries_returns_needs_review(self) -> None:
        client, storage, router = _build_client(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_REJECTED_JSON),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_REJECTED_JSON),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_REJECTED_JSON),
            ]
        )

        res = client.post(
            "/debug",
            files={"file": ("calc.py", b"def div(a, b):\n    return a / b\n", "text/plain")},
        )

        assert res.status_code == 200
        body = res.json()
        assert body["metadata"]["status"] == "needs_review"
        assert body["metadata"]["retries_used"] == 2
        assert body["validator_feedback"]["verdict"] == "needs_review"
        assert router.call_count == 7
        assert storage.runs[body["metadata"]["run_id"]]["status"] == "needs_review"

    def test_guardrail_rejections_return_400_without_calling_llm(self) -> None:
        client, _storage, router = _build_client([])

        invalid_utf8 = b"def f():\n    return '\xff\xfe'\n"
        res_utf8 = client.post(
            "/debug",
            files={"file": ("bad.py", invalid_utf8, "text/plain")},
        )
        assert res_utf8.status_code == 400
        assert res_utf8.json()["detail"]["code"] == "invalid_utf8"

        too_big = b"a" * (DEFAULT_MAX_FILE_SIZE_BYTES + 1)
        res_big = client.post(
            "/debug",
            files={"file": ("big.txt", too_big, "text/plain")},
        )
        assert res_big.status_code == 400
        assert res_big.json()["detail"]["code"] == "file_too_large"

        too_many_lines = ("\n".join(f"x_{i} = {i}" for i in range(DEFAULT_MAX_LINES + 1))).encode(
            "utf-8"
        )
        res_lines = client.post(
            "/debug",
            files={"file": ("long.py", too_many_lines, "text/plain")},
        )
        assert res_lines.status_code == 400
        assert res_lines.json()["detail"]["code"] == "too_many_lines"

        assert router.call_count == 0

    def test_quota_exceeded_returns_429_before_any_llm_call(self) -> None:
        client, _storage, router = _build_client(
            [
                _resp(_SCANNER_JSON),
                _resp(_FIXER_JSON),
                _resp(_VALIDATOR_APPROVED_JSON),
            ],
            daily_limit=1,
        )

        # First upload consumes the quota (1/1)
        first = client.post(
            "/debug",
            files={"file": ("ok.py", b"x = 1\n", "text/plain")},
            headers={"X-Client-Id": "quota-user"},
        )
        assert first.status_code == 200
        assert router.call_count == 3

        # Second upload must fail with 429 BEFORE calling the LLM router again
        second = client.post(
            "/debug",
            files={"file": ("ok2.py", b"x = 2\n", "text/plain")},
            headers={"X-Client-Id": "quota-user"},
        )
        assert second.status_code == 429
        assert second.json()["detail"]["code"] == "quota_exceeded"
        assert router.call_count == 3
