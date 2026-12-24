"""Provider-independent LLM router enforcing strict pre-first-token fallback rules.

Fallback invariant:
- If the primary provider fails BEFORE the first non-empty response token is emitted,
  the router logs the failure safely (zero credentials/secrets) and switches to the
  configured fallback provider.
- Once the FIRST response token has been emitted, fallback is strictly disabled.
  Any mid-stream failure raises `LLMStreamInterruptedError(first_token_emitted=True)`
  so callers preserve partial text and emit an SSE `error` event without ever
  splicing two providers together.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from app.core.config import Settings, get_settings
from app.rag.llm.base import BaseLLMAdapter
from app.rag.llm.exceptions import (
    LLMCancelledError,
    LLMConfigurationError,
    LLMError,
    LLMStreamInterruptedError,
)
from app.rag.llm.gemini import GeminiLLMAdapter
from app.rag.llm.ollama import OllamaLLMAdapter
from app.rag.llm.openai_adapter import OpenAILLMAdapter
from app.rag.llm.schemas import (
    LLMMessage,
    LLMProviderName,
    LLMStreamChunk,
    ProviderAvailability,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class StreamExecutionState:
    active_provider: str
    active_model: str
    fallback_used: bool = False
    fallback_from_provider: str | None = None
    first_token_emitted: bool = False
    provider_error_count: int = 0


class LLMRouter:
    """Routes chat streaming across Gemini, OpenAI, and Ollama with safe fallback."""

    def __init__(
        self,
        *,
        adapters: dict[LLMProviderName, BaseLLMAdapter],
        default_provider: LLMProviderName = "gemini",
        fallback_provider: LLMProviderName | None = "ollama",
    ) -> None:
        self._adapters = adapters
        self.default_provider = default_provider
        self.fallback_provider = fallback_provider

    def get_adapter(self, provider: LLMProviderName) -> BaseLLMAdapter:
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise LLMConfigurationError(
                f"Unsupported LLM provider '{provider}'.", provider=provider
            )
        return adapter

    def list_provider_availability(
        self,
        *,
        effective_default: LLMProviderName | None = None,
        effective_fallback: LLMProviderName | None = None,
    ) -> list[ProviderAvailability]:
        default_p = effective_default or self.default_provider
        fallback_p = (
            effective_fallback if effective_fallback is not None else self.fallback_provider
        )
        labels: dict[LLMProviderName, str] = {
            "gemini": "Google Gemini",
            "openai": "OpenAI",
            "ollama": "Local Ollama",
        }
        items: list[ProviderAvailability] = []
        for pname in ("gemini", "openai", "ollama"):
            adapter = self._adapters[pname]
            configured = adapter.is_configured()
            info = adapter.get_model_info()
            if configured:
                status_msg = (
                    "Configured via server-side environment variable."
                    if pname != "ollama"
                    else "Configured for local Ollama endpoint."
                )
            else:
                env_hint = {
                    "gemini": "Set GEMINI_API_KEY in backend environment.",
                    "openai": "Set OPENAI_API_KEY in backend environment.",
                    "ollama": "Set OLLAMA_BASE_URL and OLLAMA_MODEL in backend environment.",
                }[pname]
                status_msg = f"Not configured. {env_hint}"

            configured_model = info.model.strip() or None
            items.append(
                ProviderAvailability(
                    provider=pname,
                    display_name=labels[pname],
                    configured=configured,
                    available=configured,
                    default_model=configured_model if configured else None,
                    is_default=(pname == default_p),
                    is_fallback=(pname == fallback_p),
                    status_message=status_msg,
                )
            )
        return items

    def stream_with_fallback(
        self,
        messages: Sequence[LLMMessage],
        *,
        primary_provider: LLMProviderName | None = None,
        primary_model: str | None = None,
        fallback_provider: LLMProviderName | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 60.0,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[StreamExecutionState, Iterator[LLMStreamChunk]]:
        primary = primary_provider or self.default_provider
        fallback = fallback_provider if fallback_provider is not None else self.fallback_provider
        if fallback == primary:
            fallback = None

        primary_adapter = self.get_adapter(primary)
        state = StreamExecutionState(
            active_provider=primary,
            active_model=primary_model or primary_adapter.get_model_info().model,
        )

        def _generator() -> Iterator[LLMStreamChunk]:
            emitted_parts: list[str] = []

            def _run_adapter(
                adapter: BaseLLMAdapter, model_override: str | None
            ) -> Iterator[LLMStreamChunk]:
                for chunk in adapter.stream_text(
                    messages,
                    model=model_override,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout_seconds=timeout_seconds,
                    cancel_check=cancel_check,
                ):
                    if chunk.delta:
                        state.first_token_emitted = True
                        emitted_parts.append(chunk.delta)
                    yield chunk

            try:
                yield from _run_adapter(primary_adapter, primary_model)
                return
            except LLMCancelledError:
                raise
            except LLMError as exc:
                state.provider_error_count += 1
                logger.warning(
                    "Primary LLM provider '%s' failed (code=%s, first_token_emitted=%s)",
                    primary,
                    exc.code,
                    state.first_token_emitted,
                )
                if state.first_token_emitted:
                    raise LLMStreamInterruptedError(
                        f"Stream interrupted after partial response from '{primary}': {exc}",
                        provider=primary,
                        partial_content="".join(emitted_parts),
                        cause_code="LLM_STREAM_INTERRUPTED",
                    ) from exc

                # Pre-first-token fallback check
                if fallback is None:
                    raise
                fallback_adapter = self.get_adapter(fallback)
                if not fallback_adapter.is_configured():
                    raise

                state.fallback_used = True
                state.fallback_from_provider = primary
                state.active_provider = fallback
                state.active_model = fallback_adapter.get_model_info().model
                logger.info(
                    "Falling back from '%s' to '%s' before first token was emitted.",
                    primary,
                    fallback,
                )

            try:
                yield from _run_adapter(fallback_adapter, None)
            except LLMCancelledError:
                raise
            except LLMError as fb_exc:
                state.provider_error_count += 1
                if state.first_token_emitted:
                    raise LLMStreamInterruptedError(
                        f"Fallback stream interrupted after partial response from '{fallback}': "
                        f"{fb_exc}",
                        provider=fallback,
                        partial_content="".join(emitted_parts),
                        cause_code="LLM_STREAM_INTERRUPTED",
                    ) from fb_exc
                raise

        return state, _generator()


def build_llm_router(settings: Settings | None = None) -> LLMRouter:
    """Instantiate configured Gemini, OpenAI, and Ollama adapters from server env settings."""
    cfg = settings or get_settings()
    adapters: dict[LLMProviderName, BaseLLMAdapter] = {
        "gemini": GeminiLLMAdapter(
            api_key=cfg.gemini_api_key.get_secret_value() if cfg.gemini_api_key else None,
            default_model=cfg.gemini_model,
        ),
        "openai": OpenAILLMAdapter(
            api_key=cfg.openai_api_key.get_secret_value() if cfg.openai_api_key else None,
            default_model=cfg.openai_model,
        ),
        "ollama": OllamaLLMAdapter(
            base_url=cfg.ollama_base_url,
            default_model=cfg.ollama_model,
        ),
    }
    fb: LLMProviderName | None = (
        None if cfg.llm_fallback_provider == "none" else cfg.llm_fallback_provider
    )
    return LLMRouter(
        adapters=adapters,
        default_provider=cfg.llm_provider,
        fallback_provider=fb,
    )
