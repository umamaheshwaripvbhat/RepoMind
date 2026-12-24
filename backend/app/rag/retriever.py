"""Hybrid retrieval primitives: pgvector dense search, RRF fusion, deduplication, and metrics.

Why Hybrid Retrieval (pgvector + bm25s + RRF)?
- Dense vectors (BAAI/bge-small-en-v1.5) understand semantic concepts ("how does session
  rotation catch replay attacks?").
- BM25S lexical search excels at exact identifiers (`rotate_refresh_token`, `HTTP_403`).
- Reciprocal Rank Fusion (RRF) merges both rankings cleanly without fragile score scaling:
    RRF(d) = 1 / (k + rank_dense(d)) + 1 / (k + rank_bm25(d))   (default k = 60)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.parsing import CodeChunk
from app.rag.bm25_index import BM25SearchHit


@dataclass(frozen=True, slots=True)
class RetrievalFilters:
    branch: str | None = None
    languages: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    path_prefix: str | None = None


@dataclass(frozen=True, slots=True)
class DenseSearchHit:
    chunk_id: str
    similarity: float
    rank: int  # 1-based


@dataclass(slots=True)
class FusedCandidate:
    chunk_id: str
    vector_score: float | None = None
    vector_rank: int | None = None
    bm25_score: float | None = None
    bm25_rank: int | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


def search_dense_vectors(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    chunk_index_version: str | None,
    embedding_model: str,
    embedding_model_version: str,
    embedding_dim: int,
    query_vector: Sequence[float],
    top_k: int = 30,
    filters: RetrievalFilters | None = None,
) -> list[DenseSearchHit]:
    """Execute cosine similarity vector search via pgvector (Postgres) or numpy (SQLite tests).

    Strictly enforces workspace_id, repository_id, active chunk_index_version, and exact
    (embedding_model, embedding_model_version, embedding_dim) match so incompatible vectors
    are never mixed.
    """
    if len(query_vector) != embedding_dim:
        raise ValueError(
            f"Query vector dimension {len(query_vector)} does not match expected {embedding_dim}."
        )

    flt = filters or RetrievalFilters()
    dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"

    base_conditions = [
        CodeChunk.repository_id == repository_id,
        CodeChunk.workspace_id == workspace_id,
        CodeChunk.embedding.is_not(None),
        CodeChunk.embedding_model == embedding_model,
        CodeChunk.embedding_model_version == embedding_model_version,
        CodeChunk.embedding_dim == embedding_dim,
    ]
    if chunk_index_version:
        base_conditions.append(CodeChunk.index_version == chunk_index_version)
    if flt.branch:
        base_conditions.append(CodeChunk.branch == flt.branch)
    if flt.languages:
        base_conditions.append(CodeChunk.language.in_(list(flt.languages)))
    if flt.files:
        base_conditions.append(CodeChunk.file_path.in_(list(flt.files)))
    if flt.path_prefix:
        base_conditions.append(CodeChunk.file_path.startswith(flt.path_prefix))

    if dialect_name == "postgresql":
        # Real PostgreSQL pgvector HNSW cosine distance (<=>)
        distance_expr = CodeChunk.embedding.cosine_distance(list(query_vector))
        stmt = (
            select(CodeChunk.id, distance_expr.label("distance"))
            .where(*base_conditions)
            .order_by(distance_expr.asc())
            .limit(top_k)
        )
        rows = db.execute(stmt).all()
        hits: list[DenseSearchHit] = []
        for idx, (chunk_id, distance) in enumerate(rows, start=1):
            sim = max(0.0, min(1.0, 1.0 - float(distance)))
            hits.append(DenseSearchHit(chunk_id=str(chunk_id), similarity=sim, rank=idx))
        return hits

    # Portable exact cosine similarity fallback for SQLite test runs
    stmt = select(CodeChunk.id, CodeChunk.embedding).where(*base_conditions)
    rows = db.execute(stmt).all()
    if not rows:
        return []

    q_arr = np.asarray(query_vector, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_arr))
    if q_norm > 1e-12:
        q_arr = q_arr / q_norm

    scored: list[tuple[str, float]] = []
    for chunk_id, vec in rows:
        if vec is None or len(vec) != embedding_dim:
            continue
        c_arr = np.asarray(vec, dtype=np.float32)
        c_norm = float(np.linalg.norm(c_arr))
        if c_norm > 1e-12:
            c_arr = c_arr / c_norm
        sim = float(np.dot(q_arr, c_arr))
        scored.append((str(chunk_id), sim))

    scored.sort(key=lambda item: (-item[1], item[0]))
    return [
        DenseSearchHit(chunk_id=cid, similarity=sim, rank=idx)
        for idx, (cid, sim) in enumerate(scored[:top_k], start=1)
    ]


def reciprocal_rank_fusion(
    dense_hits: Sequence[DenseSearchHit],
    lexical_hits: Sequence[BM25SearchHit],
    *,
    rrf_k: int = 60,
    limit: int = 20,
) -> list[FusedCandidate]:
    """Fuse dense and BM25S rankings using Reciprocal Rank Fusion."""
    merged: dict[str, FusedCandidate] = {}

    for hit in dense_hits:
        cand = merged.get(hit.chunk_id)
        if cand is None:
            cand = FusedCandidate(chunk_id=hit.chunk_id, rrf_score=0.0)
            merged[hit.chunk_id] = cand
        cand.vector_score = hit.similarity
        cand.vector_rank = hit.rank
        cand.rrf_score = (cand.rrf_score or 0.0) + (1.0 / (rrf_k + hit.rank))

    for hit in lexical_hits:
        cand = merged.get(hit.chunk_id)
        if cand is None:
            cand = FusedCandidate(chunk_id=hit.chunk_id, rrf_score=0.0)
            merged[hit.chunk_id] = cand
        cand.bm25_score = hit.score
        cand.bm25_rank = hit.rank
        cand.rrf_score = (cand.rrf_score or 0.0) + (1.0 / (rrf_k + hit.rank))

    ranked = sorted(
        merged.values(),
        key=lambda c: (
            -(c.rrf_score or 0.0),
            c.vector_rank if c.vector_rank is not None else 999_999,
            c.bm25_rank if c.bm25_rank is not None else 999_999,
            c.chunk_id,
        ),
    )
    return ranked[:limit]


def deduplicate_ranked_chunks(
    candidates: Sequence[FusedCandidate],
    chunks_by_id: dict[str, CodeChunk],
    *,
    limit: int,
    overlap_threshold: float = 0.85,
) -> list[FusedCandidate]:
    """Remove duplicate chunk IDs, identical content hashes, and heavily overlapping line ranges."""
    kept: list[FusedCandidate] = []
    seen_ids: set[str] = set()
    seen_hashes: set[str] = set()
    kept_ranges_by_file: dict[str, list[tuple[int, int]]] = {}

    for cand in candidates:
        if cand.chunk_id in seen_ids:
            continue
        chunk = chunks_by_id.get(cand.chunk_id)
        if chunk is None:
            continue
        if chunk.content_hash in seen_hashes:
            continue

        # Check line-range containment / heavy overlap in the same file
        existing_ranges = kept_ranges_by_file.get(chunk.file_path, [])
        is_duplicate_span = False
        cand_len = max(1, chunk.end_line - chunk.start_line + 1)
        for ex_start, ex_end in existing_ranges:
            overlap = max(0, min(chunk.end_line, ex_end) - max(chunk.start_line, ex_start) + 1)
            if overlap / cand_len >= overlap_threshold:
                is_duplicate_span = True
                break
        if is_duplicate_span:
            continue

        seen_ids.add(cand.chunk_id)
        seen_hashes.add(chunk.content_hash)
        kept_ranges_by_file.setdefault(chunk.file_path, []).append(
            (chunk.start_line, chunk.end_line)
        )
        kept.append(cand)
        if len(kept) >= limit:
            break

    return kept


def compute_retrieval_metrics(
    *,
    retrieved_ids: Sequence[str],
    relevant_ids: set[str],
    k: int = 5,
) -> dict[str, float]:
    """Compute exact Recall@k, Precision@k, MRR, and nDCG@k (strictly bounded in [0, 1])."""
    top_k = list(retrieved_ids[:k])
    if not relevant_ids:
        return {"recall_at_k": 0.0, "precision_at_k": 0.0, "mrr": 0.0, "ndcg_at_k": 0.0}

    # Count each relevant target at most once (at its highest rank) so nDCG@k is strictly <= 1.0
    seen_relevant: set[str] = set()
    unique_hits: list[int] = []
    for item in top_k:
        if item in relevant_ids and item not in seen_relevant:
            seen_relevant.add(item)
            unique_hits.append(1)
        else:
            unique_hits.append(0)

    recall_at_k = len(seen_relevant) / len(relevant_ids)
    precision_at_k = sum(1 for item in top_k if item in relevant_ids) / max(1, len(top_k))

    mrr = 0.0
    for idx, is_rel in enumerate(unique_hits, start=1):
        if is_rel:
            mrr = 1.0 / idx
            break

    dcg = sum(rel / math.log2(idx + 1) for idx, rel in enumerate(unique_hits, start=1))
    ideal_hits = min(len(relevant_ids), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    ndcg_at_k = min(1.0, (dcg / idcg)) if idcg > 0 else 0.0

    return {
        "recall_at_k": round(recall_at_k, 4),
        "precision_at_k": round(precision_at_k, 4),
        "mrr": round(mrr, 4),
        "ndcg_at_k": round(ndcg_at_k, 4),
    }
