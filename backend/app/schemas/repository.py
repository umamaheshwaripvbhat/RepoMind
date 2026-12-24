"""Pydantic v2 request and response schemas for Stage 2 repository ingestion & scanning."""

from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.repository import (
    JobState,
    ParserType,
    ParseStatus,
    RepositorySourceType,
    RepositoryStatus,
    SecretAction,
    SecretSeverity,
)
from app.schemas.common import UTCDatetime


class GitHubRepoCreateRequest(BaseModel):
    workspace_id: UUID
    url: str = Field(min_length=15, max_length=300)
    branch: str | None = Field(default=None, max_length=100)
    name: str | None = Field(default=None, min_length=2, max_length=150)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Repository name must be at least 2 characters.")
        return cleaned


class RepositoryUpdateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=150)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Repository name must be at least 2 characters.")
        return cleaned


class FindingReviewRequest(BaseModel):
    is_false_positive: bool
    false_positive_reason: str | None = Field(default=None, max_length=255)


class IndexingJobResponse(BaseModel):
    id: UUID
    repository_id: UUID
    workspace_id: UUID
    state: JobState
    progress_pct: int
    files_discovered: int
    files_scanned: int
    retry_count: int
    max_retries: int
    error_code: str | None
    error_message: str | None
    started_at: UTCDatetime | None
    completed_at: UTCDatetime | None
    cancelled_at: UTCDatetime | None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class RepositorySummary(BaseModel):
    id: UUID
    workspace_id: UUID
    name: str
    source_type: RepositorySourceType
    source_url: str | None
    branch: str
    commit_sha: str | None
    status: RepositoryStatus
    file_count: int
    total_size_bytes: int
    language_stats: dict[str, int]
    secrets_findings_count: int
    secrets_redacted_count: int
    current_index_version: str | None = None
    symbol_count: int = 0
    chunk_count: int = 0
    parsing_error_count: int = 0
    embedding_model: str | None = None
    embedding_model_version: str | None = None
    embedding_dim: int | None = None
    vector_index_version: str | None = None
    embedded_chunk_count: int = 0
    bm25_index_version: str | None = None
    last_ingested_at: UTCDatetime | None
    last_parsed_at: UTCDatetime | None = None
    last_indexed_at: UTCDatetime | None = None
    created_at: UTCDatetime
    updated_at: UTCDatetime
    latest_job: IndexingJobResponse | None = None


class RepositoryCreateResponse(BaseModel):
    repository: RepositorySummary
    job: IndexingJobResponse


class RepositoryFileItem(BaseModel):
    id: UUID
    file_path: str
    branch: str
    language: str
    content_hash: str
    line_count: int
    byte_size: int
    is_excluded: bool
    exclusion_reason: str | None
    secrets_redacted_count: int
    parser_type: ParserType = ParserType.NONE
    parse_status: ParseStatus = ParseStatus.PENDING
    parse_error: str | None = None
    symbol_count: int = 0
    chunk_count: int = 0
    created_at: UTCDatetime


class SecretFindingItem(BaseModel):
    id: UUID
    repository_id: UUID
    job_id: UUID
    file_path: str
    line_number: int
    rule_id: str
    category: str
    severity: SecretSeverity
    scanner: str
    secret_fingerprint: str
    redacted_preview: str
    action_taken: SecretAction
    remediation: str
    is_false_positive: bool
    false_positive_reason: str | None
    reviewed_by_user_id: UUID | None
    reviewed_at: UTCDatetime | None
    created_at: UTCDatetime


class RepositoryDetailResponse(RepositorySummary):
    jobs: list[IndexingJobResponse]
    active_findings_count: int
    false_positive_findings_count: int
