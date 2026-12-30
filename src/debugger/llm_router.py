"""Config-driven free-tier LLM router with 429 and timeout fallback."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from enum import StrEnum

import httpx


class AgentRole(StrEnum):
    """Supported agent roles in the bounded debugging loop."""

    SCANNER = "scanner"
    FIXER = "fixer"
    VALIDATOR = "validator"


class Provider(StrEnum):
    """Supported zero-cost LLM API providers."""

    GEMINI = "gemini"
    OPENROUTER = "openrouter"
    GROQ = "groq"


DEFAULT_PRIMARY_MODELS: dict[AgentRole, str] = {
    AgentRole.SCANNER: "gemini-3.5-flash-lite",
    AgentRole.FIXER: "gemini-3.8-flash",
    AgentRole.VALIDATOR: "openrouter/free",
}

DEFAULT_FALLBACK_MODELS: dict[AgentRole, str] = {
    AgentRole.SCANNER: "openrouter/free",
    AgentRole.FIXER: "openrouter/free",
    AgentRole.VALIDATOR: "gemini-3.5-flash-lite",
}

DEFAULT_TIMEOUT_SECONDS = 30.0


class LLMRouterError(RuntimeError):
    """Raised when neither primary nor fallback provider can satisfy a request."""


class _RetryableProviderError(RuntimeError):
    """Internal error raised on HTTP 429 or timeout to trigger fallback routing."""


def infer_provider(model_id: str) -> Provider:
    """Infer the target free-tier provider from a model identifier."""
    normalized = model_id.strip().lower()
    if normalized.startswith("gemini"):
        return Provider.GEMINI
    if normalized.startswith("groq/"):
        return Provider.GROQ
    return Provider.OPENROUTER


@dataclass(frozen=True, slots=True)
class LLMConfig:
    """LLM routing configuration loaded from environment variables."""

    primary_models: dict[AgentRole, str] = field(
        default_factory=lambda: dict(DEFAULT_PRIMARY_MODELS)
    )
    fallback_models: dict[AgentRole, str] = field(
        default_factory=lambda: dict(DEFAULT_FALLBACK_MODELS)
    )
    api_keys: dict[Provider, str] = field(default_factory=dict)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_env(cls) -> LLMConfig:
        """Build an LLMConfig from process environment variables."""
        primary = {
            AgentRole.SCANNER: os.getenv("SCANNER_MODEL", "").strip()
            or DEFAULT_PRIMARY_MODELS[AgentRole.SCANNER],
            AgentRole.FIXER: os.getenv("FIXER_MODEL", "").strip()
            or DEFAULT_PRIMARY_MODELS[AgentRole.FIXER],
            AgentRole.VALIDATOR: os.getenv("VALIDATOR_MODEL", "").strip()
            or DEFAULT_PRIMARY_MODELS[AgentRole.VALIDATOR],
        }
        fallback = {
            AgentRole.SCANNER: os.getenv("SCANNER_FALLBACK_MODEL", "").strip()
            or DEFAULT_FALLBACK_MODELS[AgentRole.SCANNER],
            AgentRole.FIXER: os.getenv("FIXER_FALLBACK_MODEL", "").strip()
            or DEFAULT_FALLBACK_MODELS[AgentRole.FIXER],
            AgentRole.VALIDATOR: os.getenv("VALIDATOR_FALLBACK_MODEL", "").strip()
            or DEFAULT_FALLBACK_MODELS[AgentRole.VALIDATOR],
        }
        api_keys = {
            Provider.GEMINI: os.getenv("GEMINI_API_KEY", "").strip(),
            Provider.OPENROUTER: os.getenv("OPENROUTER_API_KEY", "").strip(),
            Provider.GROQ: os.getenv("GROQ_API_KEY", "").strip(),
        }
        raw_timeout = os.getenv("LLM_TIMEOUT_SECONDS", "").strip()
        timeout = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT_SECONDS
        if timeout <= 0:
            raise ValueError(f"LLM_TIMEOUT_SECONDS must be positive, got {timeout}")

        return cls(
            primary_models=primary,
            fallback_models=fallback,
            api_keys=api_keys,
            timeout_seconds=timeout,
        )


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Normalized response returned by LLMRouter.generate."""

    text: str
    provider: Provider
    model: str
    fallback_used: bool
    latency_ms: int


class LLMRouter:
    """Lightweight REST client routing agent calls with 429/timeout fallback."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.config = config or LLMConfig.from_env()
        self._client = client

    def generate(
        self,
        role: AgentRole,
        system_prompt: str,
        user_prompt: str,
    ) -> LLMResponse:
        """Call the configured primary model for `role`, falling back on 429/timeout."""
        primary_model = self.config.primary_models[role]
        primary_provider = infer_provider(primary_model)
        fallback_model = self.config.fallback_models.get(role)

        try:
            return self._call_provider(
                provider=primary_provider,
                model=primary_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                fallback_used=False,
            )
        except _RetryableProviderError as primary_exc:
            if not fallback_model or fallback_model == primary_model:
                raise LLMRouterError(
                    f"Primary model {primary_model} failed ({primary_exc}) "
                    f"and no distinct fallback is configured for {role.value}."
                ) from primary_exc

            fallback_provider = infer_provider(fallback_model)
            try:
                return self._call_provider(
                    provider=fallback_provider,
                    model=fallback_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    fallback_used=True,
                )
            except _RetryableProviderError as fallback_exc:
                raise LLMRouterError(
                    f"Both primary ({primary_model}) and fallback ({fallback_model}) "
                    f"failed for {role.value}: {fallback_exc}"
                ) from fallback_exc

    def _call_provider(
        self,
        *,
        provider: Provider,
        model: str,
        system_prompt: str,
        user_prompt: str,
        fallback_used: bool,
    ) -> LLMResponse:
        api_key = self.config.api_keys.get(provider, "")
        if not api_key:
            raise LLMRouterError(
                f"Missing API key environment variable for provider '{provider.value}'."
            )

        url, headers, payload = self._build_request(
            provider=provider,
            model=model,
            api_key=api_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

        start = time.perf_counter()
        try:
            if self._client is not None:
                response = self._client.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.config.timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self.config.timeout_seconds) as client:
                    response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise _RetryableProviderError(f"{provider.value} request timed out") from exc
        except httpx.HTTPError as exc:
            raise LLMRouterError(f"{provider.value} HTTP transport error: {type(exc).__name__}") from exc

        latency_ms = max(0, int((time.perf_counter() - start) * 1000))

        if response.status_code == 429:
            raise _RetryableProviderError(f"{provider.value} returned HTTP 429 rate limit")

        if response.status_code in {500, 502, 503, 504}:
            raise _RetryableProviderError(
                f"{provider.value} returned transient HTTP {response.status_code} for model {model}"
            )

        if response.status_code >= 400:
            raise LLMRouterError(
                f"{provider.value} returned HTTP {response.status_code} for model {model}."
            )

        text = self._extract_text(provider, response.json())
        stripped = text.strip()
        if not stripped or stripped.lower() in {"null", "none"} or "{" not in stripped:
            raise _RetryableProviderError(
                f"{provider.value} returned a non-JSON response for model {model} "
                f"(length={len(stripped)})"
            )
        return LLMResponse(
            text=text,
            provider=provider,
            model=model,
            fallback_used=fallback_used,
            latency_ms=latency_ms,
        )

    @staticmethod
    def _build_request(
        *,
        provider: Provider,
        model: str,
        api_key: str,
        system_prompt: str,
        user_prompt: str,
    ) -> tuple[str, dict[str, str], dict[str, object]]:
        if provider is Provider.GEMINI:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent"
            )
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            }
            payload: dict[str, object] = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            }
            return url, headers, payload

        if provider is Provider.GROQ:
            url = "https://api.groq.com/openai/v1/chat/completions"
            model_name = model.removeprefix("groq/").removeprefix("GROQ/")
        else:
            url = "https://openrouter.ai/api/v1/chat/completions"
            model_name = model

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        return url, headers, payload

    @staticmethod
    def _extract_text(provider: Provider, body: dict[str, object]) -> str:
        try:
            if provider is Provider.GEMINI:
                candidates = body["candidates"]
                assert isinstance(candidates, list) and candidates
                content = candidates[0]["content"]
                parts = content["parts"]
                return str(parts[0]["text"])

            choices = body["choices"]
            assert isinstance(choices, list) and choices
            message = choices[0]["message"]
            return str(message["content"])
        except (KeyError, IndexError, TypeError, AssertionError) as exc:
            raise LLMRouterError(
                f"Unexpected response shape from provider '{provider.value}'."
            ) from exc
