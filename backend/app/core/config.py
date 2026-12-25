"""Typed application configuration loaded from environment variables.

All secrets (database password, JWT signing keys, LLM API keys) live exclusively
in environment variables and are never exposed by public API endpoints.
"""

import math
from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_JWT_DEFAULT = "dev-only-replace-with-32-plus-char-random-secret"
_PLACEHOLDER_MARKERS = (
    "replace_with",
    "dev-only",
    "changeme",
    "your_",
    "example",
    "placeholder",
)


def _is_placeholder_secret(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return True
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---
    app_name: str = "RepoMind"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    cors_allowed_origins: str = "http://localhost:3000"

    # --- PostgreSQL + pgvector ---
    database_url: str = (
        "postgresql+psycopg://repomind:repomind_dev_password@localhost:5432/repomind"
    )

    # --- Redis & Celery ---
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_worker_concurrency: int = Field(default=1, ge=1, le=4)
    celery_max_tasks_per_child: int = Field(default=50, ge=1)

    # --- Storage Paths & Ingestion Limits (Stage 2+) ---
    repo_workspace_dir: str = "/data/repos"
    hf_home: str = "/root/.cache/huggingface"
    max_zip_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    max_extracted_bytes: int = Field(default=250 * 1024 * 1024, ge=1024)
    max_single_file_bytes: int = Field(default=1 * 1024 * 1024, ge=1024)
    max_files_per_repo: int = Field(default=5000, ge=10)
    max_zip_compression_ratio: float = Field(default=100.0, ge=5.0)
    max_github_repo_size_kb: int = Field(default=250_000, ge=100)
    git_clone_timeout_seconds: int = Field(default=180, ge=10, le=600)
    gitleaks_binary: str = "gitleaks"
    gitleaks_timeout_seconds: int = Field(default=120, ge=10, le=300)

    # --- Embedding, BM25S & Reranker Config (Stage 4+) ---
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_model_version: str = "v1.5"
    embedding_dim: int = Field(default=384, ge=64, le=4096)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranker_model_version: str = "v2"
    reranker_enabled_default: bool = True
    bm25_tokenizer_version: str = "code-v1"
    retrieval_rrf_k: int = Field(default=60, ge=1, le=200)
    retrieval_candidate_limit: int = Field(default=30, ge=5, le=200)
    rerank_candidate_limit: int = Field(default=20, ge=1, le=100)

    # --- LLM Provider & Chat Config (Stage 5+) ---
    llm_provider: Literal["gemini", "openai", "ollama"] = "gemini"
    llm_fallback_provider: Literal["gemini", "openai", "ollama", "none"] = "ollama"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:7b"
    llm_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    llm_max_output_tokens: int = Field(default=1500, ge=128, le=8192)
    chat_context_token_budget: int = Field(default=4500, ge=500, le=32000)
    chat_history_token_budget: int = Field(default=1200, ge=200, le=8000)
    chat_history_max_messages: int = Field(default=8, ge=2, le=30)
    chat_default_retrieval_mode: Literal["vector", "bm25", "hybrid", "hybrid_reranked"] = (
        "hybrid_reranked"
    )
    chat_default_top_k: int = Field(default=6, ge=1, le=20)
    chat_default_candidate_limit: int = Field(default=30, ge=5, le=100)
    # JSON map of per-1M token USD rates for provider-reported usage tracking
    llm_pricing_json: str = (
        '{"gemini-3.5-flash-lite":{"input_per_1m_usd":0.30,"output_per_1m_usd":2.50}}'
    )
    # Application-level monthly spending cap in USD (0 disables the guard)
    llm_monthly_budget_usd: float = Field(default=20.0, ge=0.0)

    # --- Architecture Graph & Graph-Enhanced RAG Config (Stage 6+) ---
    graph_schema_version: str = "1.0"
    graph_expansion_default_enabled: bool = False
    graph_default_max_depth: int = Field(default=2, ge=1, le=4)
    graph_max_allowed_depth: int = Field(default=4, ge=1, le=5)
    graph_default_max_nodes: int = Field(default=40, ge=5, le=200)
    graph_max_allowed_nodes: int = Field(default=200, ge=10, le=500)
    graph_default_max_expanded_chunks: int = Field(default=6, ge=1, le=20)
    graph_max_allowed_expanded_chunks: int = Field(default=15, ge=1, le=30)
    graph_stats_cache_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    rate_limit_graph_rebuild_per_minute: int = Field(default=6, ge=1, le=100)
    rate_limit_graph_expand_per_minute: int = Field(default=60, ge=5, le=600)

    # --- Security Config (Stage 1+) ---
    jwt_secret_key: SecretStr = SecretStr(_DEV_JWT_DEFAULT)
    encryption_key: SecretStr | None = None
    access_token_expire_minutes: int = Field(default=15, ge=5, le=60)
    refresh_token_expire_hours: int = Field(default=24, ge=1, le=168)
    refresh_token_remember_days: int = Field(default=14, ge=1, le=30)
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None
    rate_limit_login_per_minute: int = Field(default=10, ge=1, le=100)
    rate_limit_register_per_minute: int = Field(default=5, ge=1, le=100)

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        """Fail fast on unsafe/missing secrets when APP_ENV=production.

        Never includes raw secret values in error messages.
        """
        if self.app_env != "production":
            return self

        errors: list[str] = []

        jwt_val = self.jwt_secret_key.get_secret_value().strip()
        if jwt_val == _DEV_JWT_DEFAULT or _is_placeholder_secret(jwt_val) or len(jwt_val) < 32:
            errors.append(
                "JWT_SECRET_KEY must be a non-placeholder random secret of at least 32 characters."
            )

        enc_val = (
            self.encryption_key.get_secret_value().strip()
            if self.encryption_key is not None
            else ""
        )
        if not enc_val or _is_placeholder_secret(enc_val):
            errors.append("ENCRYPTION_KEY must be set to a valid Fernet key in production.")
        else:
            try:
                Fernet(enc_val.encode("utf-8"))
            except Exception:
                errors.append("ENCRYPTION_KEY is not a valid Fernet key.")

        if self.llm_provider == "gemini":
            gem_val = (
                self.gemini_api_key.get_secret_value().strip()
                if self.gemini_api_key is not None
                else ""
            )
            if not gem_val or _is_placeholder_secret(gem_val):
                errors.append("GEMINI_API_KEY must be configured when LLM_PROVIDER=gemini.")
        elif self.llm_provider == "openai":
            oai_val = (
                self.openai_api_key.get_secret_value().strip()
                if self.openai_api_key is not None
                else ""
            )
            if not oai_val or _is_placeholder_secret(oai_val):
                errors.append("OPENAI_API_KEY must be configured when LLM_PROVIDER=openai.")
        elif self.llm_provider == "ollama":
            if not self.ollama_base_url.strip() or not self.ollama_model.strip():
                errors.append(
                    "OLLAMA_BASE_URL and OLLAMA_MODEL must be set when LLM_PROVIDER=ollama."
                )

        # Application-level monthly LLM budget guard must be a finite positive USD limit
        if (
            not math.isfinite(self.llm_monthly_budget_usd)
            or self.llm_monthly_budget_usd <= 0.0
        ):
            errors.append(
                "LLM_MONTHLY_BUDGET_USD must be a finite positive number in production "
                "(e.g., 20.0)."
            )

        # Verify PostgreSQL and Redis URLs parse cleanly (catches unencoded special characters)
        for label, url_val in (
            ("DATABASE_URL", self.database_url),
            ("REDIS_URL", self.redis_url),
            ("CELERY_BROKER_URL", self.celery_broker_url),
            ("CELERY_RESULT_BACKEND", self.celery_result_backend),
        ):
            try:
                parsed = urlparse(url_val)
                _ = parsed.port
                if not parsed.hostname:
                    errors.append(f"{label} must include a valid hostname.")
            except ValueError:
                errors.append(
                    f"{label} could not be parsed (use URL-safe hex passwords via "
                    "`openssl rand -hex 32`)."
                )

        if errors:
            raise ValueError(
                "Invalid production configuration: " + " | ".join(errors)
            )
        return self

    @property
    def effective_cookie_secure(self) -> bool:
        """Always enforce Secure cookies in production; configurable in local HTTP dev."""
        if self.app_env == "production":
            return True
        return self.cookie_secure

    @property
    def effective_cookie_domain(self) -> str | None:
        return self.cookie_domain or None

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_allowed_origins.split(",")
            if origin.strip()
        ]

    def safe_runtime_summary(self) -> dict[str, str | int]:
        """Return non-secret runtime metadata suitable for /api/v1/ready."""
        return {
            "embedding_model": self.embedding_model,
            "embedding_model_version": self.embedding_model_version,
            "embedding_dim": self.embedding_dim,
            "reranker_model": self.reranker_model,
            "bm25_tokenizer_version": self.bm25_tokenizer_version,
            "llm_primary_provider": self.llm_provider,
            "llm_fallback_provider": self.llm_fallback_provider,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
