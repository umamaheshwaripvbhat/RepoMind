"""Provider-independent LLM adapter package (Gemini, OpenAI, Ollama + controlled fallback)."""

from app.rag.llm.base import BaseLLMAdapter, estimate_cost_from_pricing_json
from app.rag.llm.exceptions import (
    LLMCancelledError,
    LLMConfigurationError,
    LLMError,
    LLMProviderError,
    LLMRateLimitError,
    LLMStreamInterruptedError,
    LLMTimeoutError,
)
from app.rag.llm.gemini import GeminiLLMAdapter
from app.rag.llm.ollama import OllamaLLMAdapter
from app.rag.llm.openai_adapter import OpenAILLMAdapter
from app.rag.llm.router import LLMRouter, StreamExecutionState, build_llm_router
from app.rag.llm.schemas import (
    LLMGenerateResult,
    LLMMessage,
    LLMModelInfo,
    LLMProviderName,
    LLMStreamChunk,
    LLMUsage,
    ProviderAvailability,
)

__all__ = [
    "BaseLLMAdapter",
    "GeminiLLMAdapter",
    "LLMCancelledError",
    "LLMConfigurationError",
    "LLMError",
    "LLMGenerateResult",
    "LLMMessage",
    "LLMModelInfo",
    "LLMProviderError",
    "LLMProviderName",
    "LLMRateLimitError",
    "LLMRouter",
    "LLMStreamChunk",
    "LLMStreamInterruptedError",
    "LLMTimeoutError",
    "LLMUsage",
    "OllamaLLMAdapter",
    "OpenAILLMAdapter",
    "ProviderAvailability",
    "StreamExecutionState",
    "build_llm_router",
    "estimate_cost_from_pricing_json",
]
