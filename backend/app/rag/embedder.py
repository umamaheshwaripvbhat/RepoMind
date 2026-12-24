"""Dense embedding generation using Sentence Transformers (BAAI/bge-small-en-v1.5).

Why BAAI/bge-small-en-v1.5?
- Compact 384-dimensional embeddings (~130 MB weights) that run comfortably on a laptop CPU.
- High retrieval accuracy on technical and code-documentation queries.
- L2-normalized outputs map directly to PostgreSQL pgvector cosine similarity (`vector_cosine_ops`).
- Official BGE retrieval convention: prefix queries with
  "Represent this sentence for searching relevant passages: ", while encoding indexed
  chunks without a prefix.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class EmbeddingModelError(RuntimeError):
    """Raised when embedding model loading or inference fails."""


class BaseEmbedder(Protocol):
    model_name: str
    model_version: str
    embedding_dim: int

    def embed_passages(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


def compute_embedding_text_hash(text: str) -> str:
    """Stable SHA-256 fingerprint of embedding_text used to skip unchanged chunks."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_and_normalize_vector(
    vector: Sequence[float] | np.ndarray, *, expected_dim: int
) -> list[float]:
    """Validate dimensionality & finiteness and L2-normalize for cosine similarity."""
    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
    if arr.shape[0] != expected_dim:
        raise ValueError(
            f"Embedding dimension mismatch: expected {expected_dim}, got {arr.shape[0]}."
        )
    if not np.all(np.isfinite(arr)):
        raise ValueError("Embedding vector contains NaN or infinite values.")

    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return [float(x) for x in arr.tolist()]


@dataclass(frozen=True, slots=True)
class EmbeddingModelDescriptor:
    model_name: str
    model_version: str
    embedding_dim: int


class SentenceTransformerEmbedder:
    """Thread-safe, cache-backed Sentence Transformers embedder."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        model_version: str = "v1.5",
        embedding_dim: int = 384,
        cache_dir: str | None = None,
        query_prefix: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.embedding_dim = embedding_dim
        self.cache_dir = cache_dir
        if query_prefix is None:
            self.query_prefix = BGE_QUERY_INSTRUCTION if "bge-" in model_name.lower() else ""
        else:
            self.query_prefix = query_prefix
        self._model = None
        self._lock = threading.Lock()

    def _get_model(self):  # type: ignore[no-untyped-def]
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import SentenceTransformer

                if self.cache_dir:
                    os.makedirs(self.cache_dir, exist_ok=True)
                os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
                logger.info(
                    "Loading embedding model %s (version=%s, expected_dim=%d, cache=%s)",
                    self.model_name,
                    self.model_version,
                    self.embedding_dim,
                    self.cache_dir or "default",
                )
                model = SentenceTransformer(
                    self.model_name,
                    cache_folder=self.cache_dir,
                    device="cpu",
                )
                dim_fn = getattr(model, "get_embedding_dimension", None) or getattr(
                    model, "get_sentence_embedding_dimension", None
                )
                actual_dim = dim_fn() if callable(dim_fn) else None
                if actual_dim is not None and int(actual_dim) != self.embedding_dim:
                    raise EmbeddingModelError(
                        f"Configured embedding_dim={self.embedding_dim} does not match "
                        f"model '{self.model_name}' output dimension {actual_dim}."
                    )
                # Detach weights from safetensors mmap to prevent SIGBUS on macOS / volume mounts
                for param in model.parameters():
                    param.data = param.data.contiguous().clone()
                self._model = model
                return self._model
            except EmbeddingModelError:
                raise
            except Exception as exc:
                raise EmbeddingModelError(
                    f"Failed to load embedding model '{self.model_name}': {exc.__class__.__name__}"
                ) from exc

    def embed_passages(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[list[float]]:
        """Encode code chunks in CPU-friendly batches with strict dimension validation."""
        if not texts:
            return []

        effective_batch = max(1, int(batch_size))
        model = self._get_model()
        total = len(texts)
        vectors: list[list[float]] = []

        for start in range(0, total, effective_batch):
            batch = list(texts[start : start + effective_batch])
            try:
                encoded = model.encode(
                    batch,
                    batch_size=effective_batch,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
            except Exception as exc:
                raise EmbeddingModelError(
                    f"Batch embedding generation failed: {exc.__class__.__name__}"
                ) from exc

            for row in encoded:
                vectors.append(
                    validate_and_normalize_vector(row, expected_dim=self.embedding_dim)
                )

            if progress_callback is not None:
                progress_callback(min(total, start + len(batch)), total)

        return vectors

    def embed_query(self, query: str) -> list[float]:
        """Encode a single search query with BGE retrieval instruction prefix."""
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Search query must not be empty.")
        prefixed = f"{self.query_prefix}{cleaned}" if self.query_prefix else cleaned
        model = self._get_model()
        try:
            encoded = model.encode(
                [prefixed],
                batch_size=1,
                normalize_embeddings=True,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        except Exception as exc:
            raise EmbeddingModelError(
                f"Query embedding generation failed: {exc.__class__.__name__}"
            ) from exc
        return validate_and_normalize_vector(encoded[0], expected_dim=self.embedding_dim)


class DeterministicTestEmbedder:
    """Fast, deterministic 384-dim token-hashed embedder for CI / live-infra tests.

    Activated ONLY when `REPOMIND_EMBEDDER_BACKEND=deterministic_test` is explicitly
    set in the environment so live Celery workers can exercise real PostgreSQL
    pgvector persistence and cosine search without downloading Hugging Face weights.
    """

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        model_version: str = "v1.5",
        embedding_dim: int = 384,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.embedding_dim = embedding_dim

    def _encode_one(self, text: str) -> list[float]:
        vec = np.zeros(self.embedding_dim, dtype=np.float32)
        tokens = [tok for tok in text.lower().replace("_", " ").split() if tok]
        if not tokens:
            vec[0] = 1.0
        else:
            for tok in tokens:
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "big") % self.embedding_dim
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
        return validate_and_normalize_vector(vec, expected_dim=self.embedding_dim)

    def embed_passages(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        effective_batch = max(1, int(batch_size))
        total = len(texts)
        vectors: list[list[float]] = []
        for start in range(0, total, effective_batch):
            batch = texts[start : start + effective_batch]
            for item in batch:
                vectors.append(self._encode_one(item))
            if progress_callback is not None:
                progress_callback(min(total, start + len(batch)), total)
        return vectors

    def embed_query(self, query: str) -> list[float]:
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Search query must not be empty.")
        return self._encode_one(cleaned)


_EMBEDDER_CACHE: dict[tuple[str, str, str, int, str], BaseEmbedder] = {}
_CACHE_LOCK = threading.Lock()


def get_embedder(settings: Settings | None = None) -> BaseEmbedder:
    """Return a cached embedder for the active Settings."""
    cfg = settings or get_settings()
    backend = os.getenv("REPOMIND_EMBEDDER_BACKEND", "sentence_transformers").strip().lower()
    key = (
        backend,
        cfg.embedding_model,
        cfg.embedding_model_version,
        cfg.embedding_dim,
        cfg.hf_home,
    )
    with _CACHE_LOCK:
        embedder = _EMBEDDER_CACHE.get(key)
        if embedder is None:
            if backend == "deterministic_test":
                embedder = DeterministicTestEmbedder(
                    model_name=cfg.embedding_model,
                    model_version=cfg.embedding_model_version,
                    embedding_dim=cfg.embedding_dim,
                )
            else:
                embedder = SentenceTransformerEmbedder(
                    model_name=cfg.embedding_model,
                    model_version=cfg.embedding_model_version,
                    embedding_dim=cfg.embedding_dim,
                    cache_dir=cfg.hf_home,
                )
            _EMBEDDER_CACHE[key] = embedder
        return embedder


def clear_embedder_cache() -> None:
    with _CACHE_LOCK:
        _EMBEDDER_CACHE.clear()
