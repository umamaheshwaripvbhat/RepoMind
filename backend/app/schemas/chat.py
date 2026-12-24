"""Pydantic v2 request and response schemas for Stage 5 AI chat, citations, metrics & providers."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.chat import ChatRole, ChatRunStatus, FeedbackRating
from app.rag.llm.schemas import LLMProviderName
from app.schemas.common import UTCDatetime
from app.schemas.graph import GraphExpansionStatus
from app.schemas.indexing import RetrievalMode

ResponseStyle = Literal["concise", "detailed"]
FallbackProviderSetting = Literal["gemini", "openai", "ollama", "none"]


class ConversationCreateRequest(BaseModel):
    repository_id: UUID
    title: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None


class ConversationUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if not cleaned:
            raise ValueError("Conversation title cannot be blank.")
        return cleaned


class ChatRetrievalSettings(BaseModel):
    mode: RetrievalMode | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    candidate_limit: int | None = Field(default=None, ge=5, le=100)
    context_token_budget: int | None = Field(default=None, ge=500, le=32000)
    # Omit to use the configured default for the selected retrieval mode
    enable_reranker: bool | None = None
    enable_graph_expansion: bool = False
    branch: str | None = Field(default=None, max_length=100)
    languages: list[str] = Field(default_factory=list)
    file_paths: list[str] = Field(default_factory=list)
    path_prefix: str | None = Field(default=None, max_length=300)
    response_style: ResponseStyle = "concise"


class ChatRunCreateRequest(BaseModel):
    repository_id: UUID
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=4000)
    provider: LLMProviderName | None = None
    model: str | None = Field(default=None, max_length=120)
    retrieval_settings: ChatRetrievalSettings = Field(default_factory=ChatRetrievalSettings)

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question cannot be blank.")
        return cleaned


class ChatCitationResponse(BaseModel):
    """Evidence citation record.

    - `citation_id` is the evidence identifier referenced in the answer (e.g. "E1", "E2").
    - `id` is optional because streamed `citations` SSE events may be emitted before
      database persistence completes.
    """

    id: UUID | None = None
    citation_id: str
    chunk_id: UUID
    repository_id: UUID
    file_id: UUID | None
    file_path: str
    symbol_name: str | None
    language: str
    start_line: int
    end_line: int
    snippet: str
    commit_sha: str | None
    chunk_index_version: str | None
    rank: int
    is_referenced_in_answer: bool = True
    citation_location: str


class ChatTokenUsageResponse(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    source: Literal["provider_reported", "unavailable"] = "unavailable"


class ChatRunMetricsResponse(BaseModel):
    run_id: UUID
    llm_provider: LLMProviderName
    llm_model: str
    retrieval_mode: RetrievalMode
    retrieved_chunk_count: int
    context_chunk_count: int
    token_usage: ChatTokenUsageResponse
    retrieval_latency_ms: float
    generation_latency_ms: float
    total_duration_ms: float
    estimated_cost_usd: float | None
    provider_error_count: int
    # Stage 6 backward-compatible Graph-Enhanced RAG metrics
    original_retrieved_chunk_count: int | None = None
    graph_expanded_chunk_count: int = 0
    graph_traversal_latency_ms: float | None = None
    graph_nodes_visited: int = 0
    graph_edges_traversed: int = 0
    graph_expansion_status: GraphExpansionStatus = "disabled"
    graph_version_used: str | None = None
    graph_warnings: list[str] = Field(default_factory=list)


class ChatFeedbackRequest(BaseModel):
    rating: FeedbackRating
    comment: str | None = Field(default=None, max_length=1000)


class ChatFeedbackResponse(BaseModel):
    id: UUID
    message_id: UUID
    conversation_id: UUID
    user_id: UUID
    rating: FeedbackRating
    comment: str | None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class ChatMessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    run_id: UUID | None
    role: ChatRole
    content: str
    is_partial: bool
    citations: list[ChatCitationResponse] = Field(default_factory=list)
    metrics: ChatRunMetricsResponse | None = None
    feedback: ChatFeedbackResponse | None = None
    created_at: UTCDatetime


class ChatRunResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    repository_id: UUID
    workspace_id: UUID
    user_message_id: UUID | None
    assistant_message_id: UUID | None
    status: ChatRunStatus
    trace_id: str
    llm_provider: LLMProviderName
    llm_model: str
    fallback_used: bool
    fallback_from_provider: LLMProviderName | None
    first_token_emitted: bool
    retrieval_config: dict[str, Any]
    commit_sha: str | None
    chunk_index_version: str | None
    vector_index_version: str | None
    bm25_index_version: str | None
    error_code: str | None
    error_message: str | None
    retry_count: int
    events_url: str
    metrics: ChatRunMetricsResponse | None = None
    started_at: UTCDatetime | None
    completed_at: UTCDatetime | None
    cancelled_at: UTCDatetime | None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class ConversationSummary(BaseModel):
    """Repository-scoped conversation summary.

    Ownership & access model:
    - `user_id` always identifies the conversation owner (creator).
    - Conversations are private to their owner within `workspace_id` (`GET /conversations`
      lists only the authenticated user's conversations).
    - Workspace `OWNER` and `ADMIN` roles may inspect, rename, cancel, or delete
      conversations inside their workspace for moderation/audit; other workspace
      members (`MEMBER`/`VIEWER`) and non-members cannot access them.
    """

    id: UUID
    workspace_id: UUID
    repository_id: UUID
    repository_name: str
    user_id: UUID
    title: str
    message_count: int
    last_message_at: UTCDatetime | None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class ConversationDetail(ConversationSummary):
    summary: str | None
    messages: list[ChatMessageResponse]
    latest_run: ChatRunResponse | None = None


class ChatProviderInfoResponse(BaseModel):
    provider: LLMProviderName
    display_name: str
    configured: bool
    available: bool
    default_model: str | None
    is_default: bool
    is_fallback: bool
    status_message: str


class ChatConfigurationResponse(BaseModel):
    workspace_id: UUID | None
    default_provider: LLMProviderName
    fallback_provider: FallbackProviderSetting
    default_model: str | None
    default_retrieval_mode: RetrievalMode
    default_top_k: int
    default_candidate_limit: int
    default_context_token_budget: int
    graph_expansion_available: bool
    can_edit_defaults: bool
    providers: list[ChatProviderInfoResponse]


class ChatConfigurationUpdateRequest(BaseModel):
    workspace_id: UUID
    default_provider: LLMProviderName | None = None
    fallback_provider: FallbackProviderSetting | None = None
    default_model: str | None = Field(default=None, max_length=120)
    default_retrieval_mode: RetrievalMode | None = None
    default_top_k: int | None = Field(default=None, ge=1, le=20)
    default_candidate_limit: int | None = Field(default=None, ge=5, le=100)
    default_context_token_budget: int | None = Field(default=None, ge=500, le=32000)
