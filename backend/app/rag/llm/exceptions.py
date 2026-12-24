"""Typed provider-independent LLM exceptions (never leak API keys or raw secrets)."""

from __future__ import annotations


class LLMError(RuntimeError):
    """Base exception for all LLM provider failures."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        code: str = "LLM_PROVIDER_ERROR",
        retryable: bool = True,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.code = code
        self.retryable = retryable


class LLMConfigurationError(LLMError):
    """Raised when a requested LLM provider is missing credentials or invalidly configured."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            code="LLM_CONFIGURATION_ERROR",
            retryable=False,
        )


class LLMTimeoutError(LLMError):
    """Raised when an LLM request exceeds the configured timeout."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            code="LLM_TIMEOUT",
            retryable=True,
        )


class LLMRateLimitError(LLMError):
    """Raised when an LLM provider rejects a request with HTTP 429 / quota limit."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            code="LLM_RATE_LIMITED",
            retryable=True,
        )


class LLMProviderError(LLMError):
    """Raised on upstream 5xx, network, or SDK response errors."""

    def __init__(self, message: str, *, provider: str, retryable: bool = True) -> None:
        super().__init__(
            message,
            provider=provider,
            code="LLM_PROVIDER_ERROR",
            retryable=retryable,
        )


class LLMCancelledError(LLMError):
    """Raised when cooperative cancellation stops an in-flight generation."""

    def __init__(self, message: str = "Generation cancelled by user.", *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            code="LLM_CANCELLED",
            retryable=False,
        )


class LLMStreamInterruptedError(LLMError):
    """Raised when a provider fails AFTER the first response token has already been emitted.

    Provider fallback is strictly forbidden once streaming begins; callers must preserve
    already generated tokens and emit an SSE error event instead.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        partial_content: str,
        cause_code: str = "LLM_STREAM_INTERRUPTED",
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            code=cause_code,
            retryable=False,
        )
        self.partial_content = partial_content
        self.first_token_emitted = True
