"""Stage 5 ORM models: conversations, messages, durable chat runs, citations, metrics & feedback."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class ChatRole(StrEnum):
    """User-facing conversation message roles (internal system prompts are never persisted)."""

    USER = "user"
    ASSISTANT = "assistant"


class ChatRunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_CHAT_RUN_STATES: frozenset[ChatRunStatus] = frozenset(
    {
        ChatRunStatus.COMPLETED,
        ChatRunStatus.FAILED,
        ChatRunStatus.CANCELLED,
    }
)


class FeedbackRating(StrEnum):
    UP = "up"
    DOWN = "down"


class Conversation(Base):
    """Repository-scoped AI chat conversation owned by a user inside a workspace."""

    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_workspace_repo", "workspace_id", "repository_id"),
        Index("ix_conversations_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class ChatRun(Base):
    """Durable Celery-backed chat execution run tracking provider, context, versions & state."""

    __tablename__ = "chat_runs"
    __table_args__ = (
        Index("ix_chat_runs_conv_created", "conversation_id", "created_at"),
        Index("ix_chat_runs_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_message_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    assistant_message_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ChatRunStatus.QUEUED.value
    )
    celery_task_id: Mapped[str | None] = mapped_column(String(155), index=True, nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, default=lambda: uuid4().hex)
    llm_provider: Mapped[str] = mapped_column(String(30), nullable=False, default="gemini")
    llm_model: Mapped[str] = mapped_column(
        String(120), nullable=False, default="gemini-3.5-flash-lite"
    )
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fallback_from_provider: Mapped[str | None] = mapped_column(String(30), nullable=True)
    first_token_emitted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    assembled_context_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vector_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bm25_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class ChatMessage(Base):
    """Persisted user or assistant message belonging to a conversation."""

    __tablename__ = "chat_messages"
    __table_args__ = (
        Index("ix_chat_messages_conv_created", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_runs.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_partial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ChatCitation(Base):
    """Validated source-code citation linking an evidence ID ([E1]) to an exact retrieved chunk."""

    __tablename__ = "chat_citations"
    __table_args__ = (
        Index("ix_chat_citations_message_rank", "message_id", "rank"),
        Index("ix_chat_citations_run_id", "run_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    message_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_messages.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Immutable non-null reference to the exact retrieved chunk (preserved even if repo re-indexes)
    chunk_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        index=True,
        nullable=False,
    )
    citation_id: Mapped[str] = mapped_column(String(16), nullable=False)  # e.g. "E1", "E2"
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    symbol_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    language: Mapped[str] = mapped_column(String(40), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_referenced_in_answer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ChatRunEventMetadata(Base):
    """Tracks Redis Stream cursor and event counts for durable SSE replay and diagnostics."""

    __tablename__ = "chat_run_event_metadata"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_runs.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    stream_key: Mapped[str] = mapped_column(String(160), nullable=False)
    last_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_stream_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_events_published: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_event_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class ChatRunMetrics(Base):
    """Measured retrieval/generation latencies, token usage, and optional configured cost."""

    __tablename__ = "chat_run_metrics"
    __table_args__ = (
        Index("ix_chat_run_metrics_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_runs.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    llm_provider: Mapped[str] = mapped_column(String(30), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(120), nullable=False)
    retrieval_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    retrieved_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    context_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_source: Mapped[str] = mapped_column(String(30), nullable=False, default="unavailable")
    retrieval_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    generation_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider_error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Stage 6 backward-compatible Graph-Enhanced RAG metrics
    original_retrieved_chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    graph_expanded_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_traversal_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    graph_nodes_visited: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_edges_traversed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    graph_expansion_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="disabled"
    )
    graph_version_used: Mapped[str | None] = mapped_column(String(80), nullable=True)
    graph_warnings: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ChatFeedback(Base):
    """Per-user thumbs-up / thumbs-down feedback on an assistant response."""

    __tablename__ = "chat_feedback"
    __table_args__ = (
        UniqueConstraint("message_id", "user_id", name="uq_chat_feedback_message_user"),
        Index("ix_chat_feedback_workspace", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chat_messages.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    rating: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class WorkspaceChatSetting(Base):
    """Administrator-configurable LLM & retrieval defaults per workspace (zero secrets stored)."""

    __tablename__ = "workspace_chat_settings"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    default_provider: Mapped[str | None] = mapped_column(String(30), nullable=True)
    fallback_provider: Mapped[str | None] = mapped_column(String(30), nullable=True)
    default_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    default_retrieval_mode: Mapped[str | None] = mapped_column(String(30), nullable=True)
    default_top_k: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_candidate_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_context_token_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
