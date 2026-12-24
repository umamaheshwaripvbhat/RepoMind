"""Configurable Cross-Encoder reranker (cross-encoder/ms-marco-MiniLM-L-6-v2).

Why Cross-Encoder reranking?
Bi-encoders (vector search) encode the query and code chunk independently—fast,
but unable to compare fine-grained token interactions. A Cross-Encoder scores each
`(query, chunk_text)` pair jointly so query tokens attend directly to the code,
improving top-K precision. Because reranking adds CPU latency and is not guaranteed
to improve every query, RepoMind keeps it configurable and exposes raw scores and
timings so developers can verify its measured effect directly.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Sequence
from typing import Protocol

from app.core.config import Settings, get_settings
from app.rag.retriever import FusedCandidate

logger = logging.getLogger(__name__)


class RerankerModelError(RuntimeError):
    """Raised when loading or running the Cross-Encoder reranker fails."""


class BaseReranker(Protocol):
    model_name: str
    model_version: str

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[float]: ...


class CrossEncoderReranker:
    """Thread-safe, cache-backed Sentence Transformers CrossEncoder reranker."""

    def __init__(
        self,
        *,
        model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2",
        model_version: str = "v2",
        cache_dir: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.cache_dir = cache_dir
        self._model = None
        self._lock = threading.Lock()

    def _get_model(self):  # type: ignore[no-untyped-def]
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import CrossEncoder

                if self.cache_dir:
                    os.makedirs(self.cache_dir, exist_ok=True)
                    os.environ.setdefault("HF_HOME", self.cache_dir)
                os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
                logger.info(
                    "Loading Cross-Encoder reranker %s (version=%s)",
                    self.model_name,
                    self.model_version,
                )
                model = CrossEncoder(self.model_name, device="cpu")
                # Detach weights from safetensors mmap to prevent SIGBUS on macOS / volume mounts
                for param in model.model.parameters():
                    param.data = param.data.contiguous().clone()
                self._model = model
                return self._model
            except Exception as exc:
                raise RerankerModelError(
                    f"Failed to load reranker '{self.model_name}': {exc.__class__.__name__}"
                ) from exc

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        model = self._get_model()
        try:
            raw_scores = model.predict(list(pairs), show_progress_bar=False)
        except Exception as exc:
            raise RerankerModelError(
                f"Cross-Encoder prediction failed: {exc.__class__.__name__}"
            ) from exc
        return [float(score) for score in raw_scores]


def rerank_candidates(
    *,
    query: str,
    candidates: Sequence[FusedCandidate],
    texts_by_chunk_id: dict[str, str],
    reranker: BaseReranker,
    candidate_limit: int = 20,
) -> list[FusedCandidate]:
    """Score up to `candidate_limit` candidates jointly with query and re-sort descending."""
    pool = [c for c in candidates[:candidate_limit] if c.chunk_id in texts_by_chunk_id]
    if not pool:
        return []

    pairs = [(query, texts_by_chunk_id[c.chunk_id]) for c in pool]
    scores = reranker.score_pairs(pairs)
    reranked: list[FusedCandidate] = []
    for cand, score in zip(pool, scores, strict=True):
        reranked.append(
            FusedCandidate(
                chunk_id=cand.chunk_id,
                vector_score=cand.vector_score,
                vector_rank=cand.vector_rank,
                bm25_score=cand.bm25_score,
                bm25_rank=cand.bm25_rank,
                rrf_score=cand.rrf_score,
                rerank_score=round(float(score), 4),
            )
        )

    reranked.sort(
        key=lambda c: (
            -(c.rerank_score if c.rerank_score is not None else -1e9),
            -(c.rrf_score or 0.0),
            c.chunk_id,
        )
    )
    return reranked


_RERANKER_CACHE: dict[tuple[str, str, str], CrossEncoderReranker] = {}
_RERANKER_LOCK = threading.Lock()


def get_reranker(settings: Settings | None = None) -> CrossEncoderReranker:
    cfg = settings or get_settings()
    key = (cfg.reranker_model, cfg.reranker_model_version, cfg.hf_home)
    with _RERANKER_LOCK:
        reranker = _RERANKER_CACHE.get(key)
        if reranker is None:
            reranker = CrossEncoderReranker(
                model_name=cfg.reranker_model,
                model_version=cfg.reranker_model_version,
                cache_dir=cfg.hf_home,
            )
            _RERANKER_CACHE[key] = reranker
        return reranker


def clear_reranker_cache() -> None:
    with _RERANKER_LOCK:
        _RERANKER_CACHE.clear()
