"""Common BaseLLMAdapter interface and configurable pricing helper.

Why a provider-independent adapter layer?
RepoMind's RAG pipeline (retrieval -> context assembly -> grounded prompting -> citations)
never imports Gemini, OpenAI, or Ollama SDK objects directly. Switching providers or
adding a new model requires zero changes to retrieval, context building, or chat routes.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from typing import TypeVar

from pydantic import BaseModel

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


def estimate_cost_from_pricing_json(
    *,
    model: str,
    usage: LLMUsage,
    pricing_json: str,
) -> float | None:
    """Compute USD cost ONLY when real provider token counts AND pricing metadata exist.

    Never fabricates pricing assumptions or estimates when provider usage is unavailable.
    Expected `pricing_json` format:
      {"gemini-3.5-flash-lite": {"input_per_1m_usd": 0.30, "output_per_1m_usd": 2.50}}
    """
    if (
        usage.source != "provider_reported"
        or usage.input_tokens is None
        or usage.output_tokens is None
    ):
        return None
    try:
        pricing_map = json.loads(pricing_json or "{}")
    except Exception:
        return None
    if not isinstance(pricing_map, dict):
        return None

    entry = pricing_map.get(model)
    if not isinstance(entry, dict):
        return None
    in_rate = entry.get("input_per_1m_usd")
    out_rate = entry.get("output_per_1m_usd")
    cached_in_rate = entry.get("cached_input_per_1m_usd")
    if in_rate is None or out_rate is None:
        return None
    try:
        # Cached tokens are a subset of input_tokens (never additive — prevent double counting).
        cached_tok = max(0, min(int(usage.cached_input_tokens or 0), int(usage.input_tokens)))
        if cached_tok > 0 and cached_in_rate is not None:
            non_cached_in = max(0, int(usage.input_tokens) - cached_tok)
            in_cost = (non_cached_in / 1_000_000.0) * float(in_rate) + (
                cached_tok / 1_000_000.0
            ) * float(cached_in_rate)
        else:
            in_cost = (usage.input_tokens / 1_000_000.0) * float(in_rate)
        cost = in_cost + (usage.output_tokens / 1_000_000.0) * float(out_rate)
        return round(max(0.0, cost), 8)
    except (TypeError, ValueError):
        return None


class BaseLLMAdapter(ABC):
    """Provider-independent contract implemented by Gemini, OpenAI, and Ollama adapters."""

    provider_name: LLMProviderName

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if required server-side credentials/endpoint are configured."""

    @abstractmethod
    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        """Return model capabilities without exposing any credentials."""

    @abstractmethod
    def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        timeout_seconds: float = 60.0,
    ) -> LLMGenerateResult:
        """Synchronous full-text generation."""

    @abstractmethod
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
        """Yield incremental text deltas and a final chunk with provider-reported usage."""

    @abstractmethod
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
        """Generate structured JSON validated against a Pydantic v2 schema."""
