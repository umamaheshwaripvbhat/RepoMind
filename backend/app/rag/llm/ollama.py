"""Local Ollama LLM adapter using Ollama's native `/api/chat` NDJSON streaming HTTP API."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from app.rag.llm.base import BaseLLMAdapter
from app.rag.llm.exceptions import (
    LLMCancelledError,
    LLMConfigurationError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.rag.llm.schemas import (
    LLMGenerateResult,
    LLMMessage,
    LLMModelInfo,
    LLMProviderName,
    LLMStreamChunk,
    LLMUsage,
)

logger = logging.getLogger(__name__)

TModel = TypeVar("TModel", bound=BaseModel)


def _extract_ollama_usage(data: dict[str, Any]) -> LLMUsage | None:
    prompt_eval = data.get("prompt_eval_count")
    eval_count = data.get("eval_count")
    if prompt_eval is None and eval_count is None:
        return None
    in_t = int(prompt_eval) if prompt_eval is not None else None
    out_t = int(eval_count) if eval_count is not None else None
    tot_t = (in_t or 0) + (out_t or 0)
    return LLMUsage(
        input_tokens=in_t,
        output_tokens=out_t,
        total_tokens=tot_t,
        source="provider_reported",
    )


def _map_ollama_error(exc: Exception) -> LLMProviderError | LLMRateLimitError | LLMTimeoutError:
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return LLMTimeoutError("Ollama request timed out.", provider="ollama")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return LLMRateLimitError("Ollama rate limit reached.", provider="ollama")
        return LLMProviderError(
            f"Ollama returned HTTP {code}.", provider="ollama", retryable=code >= 500
        )
    return LLMProviderError(
        f"Ollama connection failed ({exc.__class__.__name__}).",
        provider="ollama",
        retryable=True,
    )


class OllamaLLMAdapter(BaseLLMAdapter):
    """Local Ollama adapter supporting streaming chat and JSON-schema structured output."""

    provider_name: LLMProviderName = "ollama"

    def __init__(
        self,
        *,
        base_url: str | None = "http://localhost:11434",
        default_model: str = "qwen2.5-coder:7b",
        http_client_factory: Callable[[float], httpx.Client] | None = None,
    ) -> None:
        self._base_url = (base_url or "").strip().rstrip("/") or None
        self._default_model = (default_model or "").strip() or None
        self._http_client_factory = http_client_factory

    def is_configured(self) -> bool:
        return bool(self._base_url and self._default_model)

    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        return LLMModelInfo(
            provider="ollama",
            model=model or self._default_model or "qwen2.5-coder:7b",
            supports_streaming=True,
            supports_structured_output=True,
            context_window_tokens=32_768,
        )

    def _client(self, timeout_seconds: float) -> httpx.Client:
        if not self._base_url:
            raise LLMConfigurationError(
                "Ollama is not configured (OLLAMA_BASE_URL is missing).",
                provider="ollama",
            )
        if self._http_client_factory is not None:
            return self._http_client_factory(timeout_seconds)
        return httpx.Client(timeout=httpx.Timeout(timeout_seconds, connect=5.0))

    def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 60.0,
    ) -> LLMGenerateResult:
        target_model = model or self._default_model
        if not target_model:
            raise LLMConfigurationError("Ollama model is not configured.", provider="ollama")
        payload = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        try:
            with self._client(timeout_seconds) as client:
                resp = client.post(f"{self._base_url}/api/chat", json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            logger.warning("Ollama generate_text failed: %s", exc.__class__.__name__)
            raise _map_ollama_error(exc) from exc

        content = str((data.get("message") or {}).get("content") or "")
        usage = _extract_ollama_usage(data) or LLMUsage()
        return LLMGenerateResult(
            content=content,
            provider="ollama",
            model=target_model,
            usage=usage,
            finish_reason=str(data.get("done_reason") or "stop"),
        )

    def stream_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 60.0,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[LLMStreamChunk]:
        target_model = model or self._default_model
        if not target_model:
            raise LLMConfigurationError("Ollama model is not configured.", provider="ollama")
        payload = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        last_usage: LLMUsage | None = None
        finish_reason: str | None = None
        try:
            with self._client(timeout_seconds) as client:
                with client.stream("POST", f"{self._base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    for raw_line in resp.iter_lines():
                        if cancel_check is not None and cancel_check():
                            raise LLMCancelledError(provider="ollama")
                        if not raw_line:
                            continue
                        data = json.loads(raw_line)
                        delta = str((data.get("message") or {}).get("content") or "")
                        if delta:
                            yield LLMStreamChunk(
                                delta=delta,
                                is_final=False,
                                provider="ollama",
                                model=target_model,
                            )
                        if data.get("done"):
                            last_usage = _extract_ollama_usage(data)
                            finish_reason = str(data.get("done_reason") or "stop")
                            break
        except LLMCancelledError:
            raise
        except Exception as exc:
            logger.warning("Ollama stream_text failed: %s", exc.__class__.__name__)
            raise _map_ollama_error(exc) from exc

        yield LLMStreamChunk(
            delta="",
            is_final=True,
            usage=last_usage or LLMUsage(),
            provider="ollama",
            model=target_model,
            finish_reason=finish_reason or "stop",
        )

    def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        *,
        response_schema: type[TModel],
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 1500,
        timeout_seconds: float = 60.0,
    ) -> tuple[TModel, LLMUsage]:
        target_model = model or self._default_model
        if not target_model:
            raise LLMConfigurationError("Ollama model is not configured.", provider="ollama")
        payload = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "format": response_schema.model_json_schema(),
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        try:
            with self._client(timeout_seconds) as client:
                resp = client.post(f"{self._base_url}/api/chat", json=payload)
                resp.raise_for_status()
                data = resp.json()
            raw_json = str((data.get("message") or {}).get("content") or "{}")
            parsed = response_schema.model_validate_json(raw_json)
        except Exception as exc:
            logger.warning("Ollama generate_structured failed: %s", exc.__class__.__name__)
            raise _map_ollama_error(exc) from exc

        return parsed, _extract_ollama_usage(data) or LLMUsage()
