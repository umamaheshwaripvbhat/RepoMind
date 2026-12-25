"""Provider-independent LLM message, usage, streaming, and metadata schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

LLMProviderName = Literal["gemini", "openai", "ollama"]


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class LLMUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    source: Literal["provider_reported", "unavailable"] = "unavailable"
    cached_input_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class LLMStreamChunk:
    delta: str = ""
    is_final: bool = False
    usage: LLMUsage | None = None
    provider: str = ""
    model: str = ""
    finish_reason: str | None = None


@dataclass(frozen=True, slots=True)
class LLMGenerateResult:
    content: str
    provider: str
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: str | None = None


@dataclass(frozen=True, slots=True)
class LLMModelInfo:
    provider: LLMProviderName
    model: str
    supports_streaming: bool = True
    supports_structured_output: bool = True
    context_window_tokens: int = 32768


@dataclass(frozen=True, slots=True)
class ProviderAvailability:
    provider: LLMProviderName
    display_name: str
    configured: bool
    available: bool
    default_model: str | None
    is_default: bool
    is_fallback: bool
    status_message: str
