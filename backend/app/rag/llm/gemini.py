"""Google Gemini LLM adapter using the official `google-genai` SDK (primary default)."""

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


def _split_system_and_contents(messages: Sequence[LLMMessage]) -> tuple[str | None, list[dict]]:
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "system":
            system_parts.append(msg.content)
        else:
            role = "model" if msg.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": msg.content}]})
    system_instruction = "\n\n".join(system_parts) if system_parts else None
    return system_instruction, contents


def _extract_gemini_usage(response_obj: Any) -> LLMUsage | None:
    meta = getattr(response_obj, "usage_metadata", None)
    if meta is None:
        return None
    prompt_tok = getattr(meta, "prompt_token_count", None)
    tool_prompt_tok = getattr(meta, "tool_use_prompt_token_count", None)
    cached_tok = getattr(meta, "cached_content_token_count", None)
    cand_tok = getattr(meta, "candidates_token_count", None)
    thoughts_tok = getattr(meta, "thoughts_token_count", None)
    total_tok = getattr(meta, "total_token_count", None)
    if (
        prompt_tok is None
        and tool_prompt_tok is None
        and cand_tok is None
        and thoughts_tok is None
        and total_tok is None
    ):
        return None
    # Gemini `prompt_token_count` ALREADY includes `cached_content_token_count` (never add twice).
    # `tool_use_prompt_token_count` is billed at input rates; `thoughts_token_count` at output.
    in_t: int | None = None
    if prompt_tok is not None or tool_prompt_tok is not None:
        in_t = int(prompt_tok or 0) + int(tool_prompt_tok or 0)
    cached_t: int | None = None
    if cached_tok is not None and in_t is not None:
        cached_t = max(0, min(int(cached_tok), int(prompt_tok or 0)))
    out_t: int | None = None
    if cand_tok is not None or thoughts_tok is not None:
        out_t = int(cand_tok or 0) + int(thoughts_tok or 0)
    tot_t = (
        int(total_tok)
        if total_tok is not None
        else ((in_t or 0) + (out_t or 0) if (in_t is not None or out_t is not None) else None)
    )
    return LLMUsage(
        input_tokens=in_t,
        output_tokens=out_t,
        total_tokens=tot_t,
        source="provider_reported",
        cached_input_tokens=cached_t,
    )


def _map_gemini_error(exc: Exception) -> LLMProviderError | LLMRateLimitError | LLMTimeoutError:
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    name = exc.__class__.__name__
    msg_lower = str(exc).lower()
    if status_code == 429 or "429" in msg_lower or "resource_exhausted" in msg_lower:
        return LLMRateLimitError(
            "Gemini API rate limit or quota exceeded.", provider="gemini"
        )
    if (
        isinstance(exc, TimeoutError)
        or status_code in (408, 504)
        or "timeout" in name.lower()
        or "timed out" in msg_lower
        or "deadline" in msg_lower
    ):
        return LLMTimeoutError("Gemini API request timed out.", provider="gemini")
    if status_code in (401, 403):
        return LLMProviderError(
            "Gemini API authentication failed; check GEMINI_API_KEY.",
            provider="gemini",
            retryable=False,
        )
    return LLMProviderError(
        f"Gemini API request failed ({name}).",
        provider="gemini",
        retryable=True,
    )


class GeminiLLMAdapter(BaseLLMAdapter):
    """Official Google Gemini adapter powered by `google.genai.Client`."""

    provider_name: LLMProviderName = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        default_model: str = "gemini-3.5-flash-lite",
        client_factory: Callable[[str, float], Any] | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._default_model = default_model
        self._client_factory = client_factory

    def is_configured(self) -> bool:
        return self._api_key is not None

    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        return LLMModelInfo(
            provider="gemini",
            model=model or self._default_model,
            supports_streaming=True,
            supports_structured_output=True,
            context_window_tokens=1_000_000,
        )

    def _build_client(self, timeout_seconds: float) -> Any:
        if not self._api_key:
            raise LLMConfigurationError(
                "Gemini is not configured (GEMINI_API_KEY is missing).",
                provider="gemini",
            )
        if self._client_factory is not None:
            return self._client_factory(self._api_key, timeout_seconds)
        from google import genai
        from google.genai import types

        http_opts = types.HttpOptions(timeout=int(max(1, timeout_seconds) * 1000))
        return genai.Client(api_key=self._api_key, http_options=http_opts)

    def _build_config(
        self,
        *,
        system_instruction: str | None,
        temperature: float,
        max_tokens: int,
        response_schema: type[BaseModel] | None = None,
    ) -> Any:
        config_dict: dict[str, Any] = {
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if system_instruction:
            config_dict["system_instruction"] = system_instruction
        if response_schema is not None:
            config_dict["response_mime_type"] = "application/json"
            config_dict["response_schema"] = response_schema
        try:
            from google.genai import types

            return types.GenerateContentConfig(**config_dict)
        except Exception:
            return config_dict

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
        sys_inst, contents = _split_system_and_contents(messages)
        config = self._build_config(
            system_instruction=sys_inst,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        try:
            resp = client.models.generate_content(
                model=target_model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            logger.warning("Gemini generate_text failed: %s", exc.__class__.__name__)
            raise _map_gemini_error(exc) from exc

        text = getattr(resp, "text", None) or ""
        usage = _extract_gemini_usage(resp) or LLMUsage()
        return LLMGenerateResult(
            content=text,
            provider="gemini",
            model=target_model,
            usage=usage,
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
        sys_inst, contents = _split_system_and_contents(messages)
        config = self._build_config(
            system_instruction=sys_inst,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        last_usage: LLMUsage | None = None
        try:
            stream = client.models.generate_content_stream(
                model=target_model,
                contents=contents,
                config=config,
            )
            for chunk in stream:
                if cancel_check is not None and cancel_check():
                    raise LLMCancelledError(provider="gemini")
                chunk_usage = _extract_gemini_usage(chunk)
                if chunk_usage is not None:
                    last_usage = chunk_usage
                delta = getattr(chunk, "text", None) or ""
                if delta:
                    yield LLMStreamChunk(
                        delta=delta,
                        is_final=False,
                        provider="gemini",
                        model=target_model,
                    )
        except LLMCancelledError:
            raise
        except Exception as exc:
            logger.warning("Gemini stream_text failed: %s", exc.__class__.__name__)
            raise _map_gemini_error(exc) from exc

        yield LLMStreamChunk(
            delta="",
            is_final=True,
            usage=last_usage or LLMUsage(),
            provider="gemini",
            model=target_model,
            finish_reason="stop",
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
        sys_inst, contents = _split_system_and_contents(messages)
        config = self._build_config(
            system_instruction=sys_inst,
            temperature=temperature,
            max_tokens=max_tokens,
            response_schema=response_schema,
        )
        try:
            resp = client.models.generate_content(
                model=target_model,
                contents=contents,
                config=config,
            )
            raw_json = getattr(resp, "text", None) or "{}"
            parsed = response_schema.model_validate_json(raw_json)
        except Exception as exc:
            logger.warning("Gemini generate_structured failed: %s", exc.__class__.__name__)
            raise _map_gemini_error(exc) from exc

        return parsed, _extract_gemini_usage(resp) or LLMUsage()
