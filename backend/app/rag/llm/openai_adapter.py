"""OpenAI LLM adapter using the official `openai` SDK."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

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


def _extract_openai_usage(usage_obj: Any) -> LLMUsage | None:
    if usage_obj is None:
        return None
    prompt_t = getattr(usage_obj, "prompt_tokens", None)
    comp_t = getattr(usage_obj, "completion_tokens", None)
    tot_t = getattr(usage_obj, "total_tokens", None)
    if prompt_t is None and comp_t is None and tot_t is None:
        return None
    return LLMUsage(
        input_tokens=int(prompt_t) if prompt_t is not None else None,
        output_tokens=int(comp_t) if comp_t is not None else None,
        total_tokens=int(tot_t) if tot_t is not None else None,
        source="provider_reported",
    )


def _map_openai_error(exc: Exception) -> LLMProviderError | LLMRateLimitError | LLMTimeoutError:
    status_code = getattr(exc, "status_code", None)
    name = exc.__class__.__name__
    msg_lower = str(exc).lower()
    if status_code == 429 or "ratelimit" in name.lower():
        return LLMRateLimitError("OpenAI API rate limit exceeded.", provider="openai")
    if (
        isinstance(exc, TimeoutError)
        or status_code in (408, 504)
        or "timeout" in name.lower()
        or "timed out" in msg_lower
    ):
        return LLMTimeoutError("OpenAI API request timed out.", provider="openai")
    if status_code in (401, 403):
        return LLMProviderError(
            "OpenAI API authentication failed; check OPENAI_API_KEY.",
            provider="openai",
            retryable=False,
        )
    return LLMProviderError(
        f"OpenAI API request failed ({name}).",
        provider="openai",
        retryable=True,
    )


class OpenAILLMAdapter(BaseLLMAdapter):
    """Official OpenAI Chat Completions adapter."""

    provider_name: LLMProviderName = "openai"

    def __init__(
        self,
        *,
        api_key: str | None,
        default_model: str = "gpt-4o-mini",
        client_factory: Callable[[str, float], Any] | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._default_model = default_model
        self._client_factory = client_factory

    def is_configured(self) -> bool:
        return self._api_key is not None

    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        return LLMModelInfo(
            provider="openai",
            model=model or self._default_model,
            supports_streaming=True,
            supports_structured_output=True,
            context_window_tokens=128_000,
        )

    def _build_client(self, timeout_seconds: float) -> Any:
        if not self._api_key:
            raise LLMConfigurationError(
                "OpenAI is not configured (OPENAI_API_KEY is missing).",
                provider="openai",
            )
        if self._client_factory is not None:
            return self._client_factory(self._api_key, timeout_seconds)
        from openai import OpenAI

        return OpenAI(api_key=self._api_key, timeout=timeout_seconds, max_retries=0)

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
        client = self._build_client(timeout_seconds)
        payload = [{"role": m.role, "content": m.content} for m in messages]
        try:
            resp = client.chat.completions.create(
                model=target_model,
                messages=payload,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except Exception as exc:
            logger.warning("OpenAI generate_text failed: %s", exc.__class__.__name__)
            raise _map_openai_error(exc) from exc

        choice = resp.choices[0] if getattr(resp, "choices", None) else None
        content = getattr(getattr(choice, "message", None), "content", None) or ""
        finish_reason = getattr(choice, "finish_reason", None)
        usage = _extract_openai_usage(getattr(resp, "usage", None)) or LLMUsage()
        return LLMGenerateResult(
            content=content,
            provider="openai",
            model=target_model,
            usage=usage,
            finish_reason=finish_reason,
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
        client = self._build_client(timeout_seconds)
        payload = [{"role": m.role, "content": m.content} for m in messages]
        last_usage: LLMUsage | None = None
        finish_reason: str | None = None

        try:
            stream = client.chat.completions.create(
                model=target_model,
                messages=payload,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
                stream_options={"include_usage": True},
            )
            for event in stream:
                if cancel_check is not None and cancel_check():
                    raise LLMCancelledError(provider="openai")
                event_usage = _extract_openai_usage(getattr(event, "usage", None))
                if event_usage is not None:
                    last_usage = event_usage
                choices = getattr(event, "choices", None) or []
                if choices:
                    delta_obj = getattr(choices[0], "delta", None)
                    delta = getattr(delta_obj, "content", None) or ""
                    fr = getattr(choices[0], "finish_reason", None)
                    if fr:
                        finish_reason = fr
                    if delta:
                        yield LLMStreamChunk(
                            delta=delta,
                            is_final=False,
                            provider="openai",
                            model=target_model,
                        )
        except LLMCancelledError:
            raise
        except Exception as exc:
            logger.warning("OpenAI stream_text failed: %s", exc.__class__.__name__)
            raise _map_openai_error(exc) from exc

        yield LLMStreamChunk(
            delta="",
            is_final=True,
            usage=last_usage or LLMUsage(),
            provider="openai",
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
        client = self._build_client(timeout_seconds)
        payload = [{"role": m.role, "content": m.content} for m in messages]
        try:
            resp = client.chat.completions.create(
                model=target_model,
                messages=payload,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": response_schema.__name__,
                        "schema": response_schema.model_json_schema(),
                    },
                },
            )
            choice = resp.choices[0] if getattr(resp, "choices", None) else None
            raw_json = getattr(getattr(choice, "message", None), "content", None) or "{}"
            parsed = response_schema.model_validate_json(raw_json)
        except Exception as exc:
            logger.warning("OpenAI generate_structured failed: %s", exc.__class__.__name__)
            raise _map_openai_error(exc) from exc

        return parsed, _extract_openai_usage(getattr(resp, "usage", None)) or LLMUsage()
