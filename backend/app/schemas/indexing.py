"""Pydantic v2 request and response schemas for Stage 4 indexing, versioning, and hybrid search."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.repository import RepositoryStatus
from app.schemas.common import UTCDatetime
from app.schemas.repository import IndexingJobResponse

RetrievalMode = Literal["vector", "bm25", "hybrid", "hybrid_reranked"]
RetrievalSource = Literal["vector", "bm25"]


class IndexBuildRequest(BaseModel):
    batch_size: int | None = Field(default=None, ge=1, le=256)
    force_rebuild: bool = False


class IndexBuildMetadataResponse(BaseModel):
    id: UUID
    job_id: UUID
    repository_id: UUID
    commit_sha: str | None
    chunk_index_version: str
    vector_index_version: str
    bm25_index_version: str
    embedding_model: str
    embedding_model_version: str
    embedding_dim: int
    batch_size: int
    chunks_total: int
    chunks_embedded: int
    chunks_reused: int
    bm25_docs_indexed: int
    bm25_tokenizer_config: dict[str, Any]
    reranker_config: dict[str, Any]
    embedding_duration_ms: int
    bm25_duration_ms: int
    created_at: UTCDatetime
    updated_at: UTCDatetime


class IndexingStatusResponse(BaseModel):
    repository_id: UUID
    repository_status: RepositoryStatus
    commit_sha: str | None
    chunk_index_version: str | None
    vector_index_version: str | None
    bm25_index_version: str | None
    bm25_commit_sha: str | None
    bm25_tokenizer_config: dict[str, Any]
    embedding_model: str | None
    embedding_model_version: str | None
    embedding_dim: int | None
    configured_embedding_model: str
    configured_embedding_model_version: str
    configured_embedding_dim: int
    reindex_required: bool
    reindex_reason: str | None
    reranker_config: dict[str, Any]
    chunk_count: int
    embedded_chunk_count: int
    last_indexed_at: UTCDatetime | None
    latest_indexing_job: IndexingJobResponse | None
    metadata: IndexBuildMetadataResponse | None


class RetrievalFiltersRequest(BaseModel):
    branch: str | None = Field(default=None, max_length=100)
    languages: list[str] = Field(default_factory=list)
    file_paths: list[str] = Field(default_factory=list)
    path_prefix: str | None = Field(default=None, max_length=300)


class RetrievalRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    mode: RetrievalMode = "hybrid_reranked"
    top_k: int = Field(default=5, ge=1, le=30)
    candidate_limit: int = Field(default=30, ge=5, le=100)
    rerank_candidate_limit: int = Field(default=20, ge=1, le=50)
    enable_reranker: bool | None = None
    rrf_k: int = Field(default=60, ge=1, le=200)
    filters: RetrievalFiltersRequest = Field(default_factory=RetrievalFiltersRequest)


class SearchTimingsMs(BaseModel):
    embed_ms: float
    vector_ms: float
    bm25_ms: float
    rrf_ms: float
    rerank_ms: float
    total_ms: float


class RetrievedCodeChunk(BaseModel):
    chunk_id: UUID
    file_id: UUID
    file_path: str
    language: str
    symbol_name: str | None
    start_line: int
    end_line: int
    content: str
    rank: int
    retrieval_sources: list[RetrievalSource]
    dense_score: float | None = None
    bm25_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    branch: str
    chunk_type: str
    symbol_ids: list[UUID]
    parent_symbol: str | None
    token_count: int
    citation_location: str
    contains_redacted_secrets: bool
    vector_rank: int | None = None
    bm25_rank: int | None = None


class RetrievalResponse(BaseModel):
    query: str
    mode: RetrievalMode
    results: list[RetrievedCodeChunk]
    candidate_count: int
    latency_ms: float
    embedding_model: str
    embedding_dimensions: int
    vector_index_version: str
    bm25_index_version: str
    effective_mode: RetrievalMode
    timings_ms: SearchTimingsMs
    warnings: list[str]
    commit_sha: str | None
    current_index_version: str | None
    embedding_model_version: str | None
    reranker_model: str
    reranker_applied: bool
