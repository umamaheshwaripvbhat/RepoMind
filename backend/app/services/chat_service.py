"""Stage 5 durable AI chat, conversation management, citation validation & provider settings."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.core.secret_scanner import redact_secrets_in_text
from app.models.chat import (
    TERMINAL_CHAT_RUN_STATES,
    ChatCitation,
    ChatFeedback,
    ChatMessage,
    ChatRole,
    ChatRun,
    ChatRunEventMetadata,
    ChatRunMetrics,
    ChatRunStatus,
    Conversation,
    FeedbackRating,
    WorkspaceChatSetting,
)
from app.models.repository import Repository
from app.models.user import User
from app.models.workspace import WorkspaceRole
from app.rag.citations import validate_and_sanitize_citations
from app.rag.context_builder import (
    ResponseStyle,
    assemble_chat_context,
    build_grounded_messages,
    update_conversation_summary,
)
from app.rag.embedder import BaseEmbedder
from app.rag.llm import (
    LLMCancelledError,
    LLMError,
    LLMProviderName,
    LLMRouter,
    LLMStreamInterruptedError,
    LLMUsage,
    build_llm_router,
    estimate_cost_from_pricing_json,
)
from app.rag.reranker import BaseReranker
from app.schemas.chat import (
    ChatCitationResponse,
    ChatConfigurationResponse,
    ChatConfigurationUpdateRequest,
    ChatFeedbackRequest,
    ChatFeedbackResponse,
    ChatMessageResponse,
    ChatProviderInfoResponse,
    ChatRunCreateRequest,
    ChatRunMetricsResponse,
    ChatRunResponse,
    ChatTokenUsageResponse,
    ConversationCreateRequest,
    ConversationDetail,
    ConversationSummary,
    FallbackProviderSetting,
)
from app.schemas.graph import GraphExpansionStatus
from app.schemas.indexing import RetrievalFiltersRequest, RetrievalMode, RetrievalRequest
from app.services.chat_events import (
    chat_stream_key,
    clear_chat_run_cancel,
    is_chat_run_cancelled_in_redis,
    publish_chat_event,
    request_chat_run_cancel,
)
from app.services.graph.graph_expansion import expand_retrieved_chunks_with_graph
from app.services.indexing_service import search_repository
from app.services.llm_budget import (
    mark_llm_budget_execution_started,
    release_llm_budget_reservation,
    renew_llm_budget_reservation_lease,
    reserve_llm_budget,
    settle_llm_budget_reservation,
)
from app.services.repository_service import get_repository_for_user
from app.services.workspace_service import get_membership_or_404

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _citation_location(file_path: str, start_line: int, end_line: int) -> str:
    return f"{file_path}:L{start_line}-L{end_line}"


def _auto_title(question: str) -> str:
    cleaned = " ".join(question.strip().split())
    if len(cleaned) <= 72:
        return cleaned or "New Conversation"
    return cleaned[:69].rstrip() + "..."


def _dispatch_chat_task(run_id: UUID) -> str | None:
    from app.workers.tasks import execute_chat_run_task

    try:
        async_result = execute_chat_run_task.apply_async(args=[str(run_id)], queue="chat")
        return str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery chat task: %s", exc.__class__.__name__)
        return None


def _to_citation_response(row: ChatCitation) -> ChatCitationResponse:
    return ChatCitationResponse(
        id=row.id,
        citation_id=row.citation_id,
        chunk_id=row.chunk_id,
        repository_id=row.repository_id,
        file_id=row.file_id,
        file_path=row.file_path,
        symbol_name=row.symbol_name,
        language=row.language,
        start_line=row.start_line,
        end_line=row.end_line,
        snippet=row.snippet,
        commit_sha=row.commit_sha,
        chunk_index_version=row.chunk_index_version,
        rank=row.rank,
        is_referenced_in_answer=row.is_referenced_in_answer,
        citation_location=_citation_location(row.file_path, row.start_line, row.end_line),
    )


def _to_metrics_response(row: ChatRunMetrics) -> ChatRunMetricsResponse:
    source: Literal["provider_reported", "unavailable"] = (
        "provider_reported" if row.usage_source == "provider_reported" else "unavailable"
    )
    return ChatRunMetricsResponse(
        run_id=row.run_id,
        llm_provider=cast(LLMProviderName, row.llm_provider),
        llm_model=row.llm_model,
        retrieval_mode=cast(RetrievalMode, row.retrieval_mode),
        retrieved_chunk_count=row.retrieved_chunk_count,
        context_chunk_count=row.context_chunk_count,
        token_usage=ChatTokenUsageResponse(
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            total_tokens=row.total_tokens,
            source=source,
        ),
        retrieval_latency_ms=round(row.retrieval_latency_ms, 2),
        generation_latency_ms=round(row.generation_latency_ms, 2),
        total_duration_ms=round(row.total_duration_ms, 2),
        estimated_cost_usd=row.estimated_cost_usd,
        provider_error_count=row.provider_error_count,
        original_retrieved_chunk_count=row.original_retrieved_chunk_count,
        graph_expanded_chunk_count=row.graph_expanded_chunk_count,
        graph_traversal_latency_ms=(
            round(row.graph_traversal_latency_ms, 2)
            if row.graph_traversal_latency_ms is not None
            else None
        ),
        graph_nodes_visited=row.graph_nodes_visited,
        graph_edges_traversed=row.graph_edges_traversed,
        graph_expansion_status=cast(
            GraphExpansionStatus, row.graph_expansion_status or "disabled"
        ),
        graph_version_used=row.graph_version_used,
        graph_warnings=list(row.graph_warnings or []),
    )


def _to_feedback_response(row: ChatFeedback) -> ChatFeedbackResponse:
    return ChatFeedbackResponse(
        id=row.id,
        message_id=row.message_id,
        conversation_id=row.conversation_id,
        user_id=row.user_id,
        rating=FeedbackRating(row.rating),
        comment=row.comment,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_chat_run_response(
    run: ChatRun, *, metrics: ChatRunMetrics | None = None
) -> ChatRunResponse:
    return ChatRunResponse(
        id=run.id,
        conversation_id=run.conversation_id,
        repository_id=run.repository_id,
        workspace_id=run.workspace_id,
        user_message_id=run.user_message_id,
        assistant_message_id=run.assistant_message_id,
        status=ChatRunStatus(run.status),
        trace_id=run.trace_id,
        llm_provider=cast(LLMProviderName, run.llm_provider),
        llm_model=run.llm_model,
        fallback_used=run.fallback_used,
        fallback_from_provider=(
            cast(LLMProviderName, run.fallback_from_provider)
            if run.fallback_from_provider
            else None
        ),
        first_token_emitted=run.first_token_emitted,
        retrieval_config=dict(run.retrieval_config or {}),
        commit_sha=run.commit_sha,
        chunk_index_version=run.chunk_index_version,
        vector_index_version=run.vector_index_version,
        bm25_index_version=run.bm25_index_version,
        error_code=run.error_code,
        error_message=run.error_message,
        retry_count=run.retry_count,
        events_url=f"/api/v1/chat/runs/{run.id}/events",
        metrics=_to_metrics_response(metrics) if metrics else None,
        started_at=run.started_at,
        completed_at=run.completed_at,
        cancelled_at=run.cancelled_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _get_conversation_for_user(
    db: Session,
    *,
    conversation_id: UUID,
    user_id: UUID,
    require_owner_or_admin: bool = False,
) -> tuple[Conversation, Repository]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="CONVERSATION_NOT_FOUND",
            message="Conversation not found.",
        )
    _, membership = get_membership_or_404(
        db,
        workspace_id=conv.workspace_id,
        user_id=user_id,
        min_role=WorkspaceRole.VIEWER,
    )
    if conv.user_id != user_id:
        if require_owner_or_admin and membership.role not in (
            WorkspaceRole.OWNER.value,
            WorkspaceRole.ADMIN.value,
        ):
            raise APIError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="CONVERSATION_FORBIDDEN",
                message="You do not have permission to modify this conversation.",
            )
        if not require_owner_or_admin and membership.role not in (
            WorkspaceRole.OWNER.value,
            WorkspaceRole.ADMIN.value,
        ):
            raise APIError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="CONVERSATION_NOT_FOUND",
                message="Conversation not found.",
            )
    repo = db.get(Repository, conv.repository_id)
    if repo is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="REPOSITORY_NOT_FOUND",
            message="Associated repository not found.",
        )
    return conv, repo


def get_chat_run_for_user(
    db: Session, *, run_id: UUID, user_id: UUID, require_owner_or_admin: bool = False
) -> ChatRun:
    run = db.get(ChatRun, run_id)
    if run is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="CHAT_RUN_NOT_FOUND",
            message="Chat execution run not found.",
        )
    _, membership = get_membership_or_404(
        db,
        workspace_id=run.workspace_id,
        user_id=user_id,
        min_role=WorkspaceRole.VIEWER,
    )
    if run.user_id != user_id and membership.role not in (
        WorkspaceRole.OWNER.value,
        WorkspaceRole.ADMIN.value,
    ):
        raise APIError(
            status_code=(
                status.HTTP_403_FORBIDDEN
                if require_owner_or_admin
                else status.HTTP_404_NOT_FOUND
            ),
            code="CHAT_RUN_FORBIDDEN" if require_owner_or_admin else "CHAT_RUN_NOT_FOUND",
            message="You do not have access to this chat run.",
        )
    return run


# --- Provider & Configuration Management ---


def _resolve_workspace_defaults(
    db: Session, *, workspace_id: UUID | None, cfg: Settings
) -> tuple[
    LLMProviderName,
    FallbackProviderSetting,
    str | None,
    RetrievalMode,
    int,
    int,
    int,
]:
    ws_setting = (
        db.scalar(
            select(WorkspaceChatSetting).where(
                WorkspaceChatSetting.workspace_id == workspace_id
            )
        )
        if workspace_id is not None
        else None
    )

    provider = cast(
        LLMProviderName,
        (ws_setting.default_provider if ws_setting and ws_setting.default_provider else None)
        or cfg.llm_provider,
    )
    fallback = cast(
        FallbackProviderSetting,
        (ws_setting.fallback_provider if ws_setting and ws_setting.fallback_provider else None)
        or cfg.llm_fallback_provider,
    )
    router = build_llm_router(cfg)
    provider_configured = router.get_adapter(provider).is_configured()
    default_models: dict[LLMProviderName, str | None] = {
        "gemini": cfg.gemini_model.strip() or None,
        "openai": cfg.openai_model.strip() or None,
        "ollama": cfg.ollama_model.strip() or None,
    }
    if ws_setting and ws_setting.default_model and ws_setting.default_model.strip():
        model: str | None = ws_setting.default_model.strip()
    elif provider_configured:
        model = default_models[provider]
    else:
        model = None
    mode = cast(
        RetrievalMode,
        (
            ws_setting.default_retrieval_mode
            if ws_setting and ws_setting.default_retrieval_mode
            else None
        )
        or cfg.chat_default_retrieval_mode,
    )
    top_k = (
        ws_setting.default_top_k
        if ws_setting and ws_setting.default_top_k is not None
        else cfg.chat_default_top_k
    )
    cand_limit = (
        ws_setting.default_candidate_limit
        if ws_setting and ws_setting.default_candidate_limit is not None
        else cfg.chat_default_candidate_limit
    )
    budget = (
        ws_setting.default_context_token_budget
        if ws_setting and ws_setting.default_context_token_budget is not None
        else cfg.chat_context_token_budget
    )
    return provider, fallback, model, mode, top_k, cand_limit, budget


def get_chat_configuration(
    db: Session,
    *,
    user_id: UUID,
    workspace_id: UUID | None = None,
    settings: Settings | None = None,
) -> ChatConfigurationResponse:
    cfg = settings or get_settings()
    can_edit = False
    if workspace_id is not None:
        _, membership = get_membership_or_404(
            db, workspace_id=workspace_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
        )
        can_edit = membership.role in (
            WorkspaceRole.OWNER.value,
            WorkspaceRole.ADMIN.value,
        )

    provider, fallback, model, mode, top_k, cand_limit, budget = _resolve_workspace_defaults(
        db, workspace_id=workspace_id, cfg=cfg
    )
    router = build_llm_router(cfg)
    fb_arg: LLMProviderName | None = None if fallback == "none" else fallback
    avail = router.list_provider_availability(
        effective_default=provider, effective_fallback=fb_arg
    )
    return ChatConfigurationResponse(
        workspace_id=workspace_id,
        default_provider=provider,
        fallback_provider=fallback,
        default_model=model,
        default_retrieval_mode=mode,
        default_top_k=top_k,
        default_candidate_limit=cand_limit,
        default_context_token_budget=budget,
        graph_expansion_available=True,  # Stage 6 NetworkX Architecture Graph is live
        can_edit_defaults=can_edit,
        providers=[
            ChatProviderInfoResponse(
                provider=p.provider,
                display_name=p.display_name,
                configured=p.configured,
                available=p.available,
                default_model=p.default_model,
                is_default=p.is_default,
                is_fallback=p.is_fallback,
                status_message=p.status_message,
            )
            for p in avail
        ],
    )


def update_chat_configuration(
    db: Session,
    *,
    user: User,
    payload: ChatConfigurationUpdateRequest,
    settings: Settings | None = None,
) -> ChatConfigurationResponse:
    """Allow workspace ADMIN/OWNER to save default provider/model/retrieval preferences."""
    cfg = settings or get_settings()
    get_membership_or_404(
        db,
        workspace_id=payload.workspace_id,
        user_id=user.id,
        min_role=WorkspaceRole.ADMIN,
    )
    row = db.scalar(
        select(WorkspaceChatSetting).where(
            WorkspaceChatSetting.workspace_id == payload.workspace_id
        )
    )
    if row is None:
        row = WorkspaceChatSetting(workspace_id=payload.workspace_id)
        db.add(row)

    if payload.default_provider is not None:
        row.default_provider = payload.default_provider
    if payload.fallback_provider is not None:
        row.fallback_provider = payload.fallback_provider
    if payload.default_model is not None:
        row.default_model = payload.default_model.strip() or None
    if payload.default_retrieval_mode is not None:
        row.default_retrieval_mode = payload.default_retrieval_mode
    if payload.default_top_k is not None:
        row.default_top_k = payload.default_top_k
    if payload.default_candidate_limit is not None:
        row.default_candidate_limit = payload.default_candidate_limit
    if payload.default_context_token_budget is not None:
        row.default_context_token_budget = payload.default_context_token_budget
    row.updated_by_user_id = user.id
    db.commit()
    return get_chat_configuration(
        db, user_id=user.id, workspace_id=payload.workspace_id, settings=cfg
    )


# --- Conversation Management ---


def create_conversation(
    db: Session, *, user: User, payload: ConversationCreateRequest
) -> ConversationSummary:
    repo = get_repository_for_user(
        db, repo_id=payload.repository_id, user_id=user.id, min_role=WorkspaceRole.VIEWER
    )
    conv = Conversation(
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        user_id=user.id,
        title=payload.title or f"Chat on {repo.name}",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummary(
        id=conv.id,
        workspace_id=conv.workspace_id,
        repository_id=conv.repository_id,
        repository_name=repo.name,
        user_id=conv.user_id,
        title=conv.title,
        message_count=conv.message_count,
        last_message_at=conv.last_message_at,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def list_conversations(
    db: Session,
    *,
    user_id: UUID,
    workspace_id: UUID,
    repository_id: UUID | None = None,
    query: str | None = None,
) -> list[ConversationSummary]:
    get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    stmt = (
        select(Conversation, Repository.name)
        .join(Repository, Repository.id == Conversation.repository_id)
        .where(
            Conversation.workspace_id == workspace_id,
            Conversation.user_id == user_id,
        )
    )
    if repository_id is not None:
        stmt = stmt.where(Conversation.repository_id == repository_id)
    if query and query.strip():
        stmt = stmt.where(Conversation.title.ilike(f"%{query.strip()}%"))
    stmt = stmt.order_by(Conversation.updated_at.desc()).limit(100)

    rows = db.execute(stmt).all()
    return [
        ConversationSummary(
            id=conv.id,
            workspace_id=conv.workspace_id,
            repository_id=conv.repository_id,
            repository_name=repo_name,
            user_id=conv.user_id,
            title=conv.title,
            message_count=conv.message_count,
            last_message_at=conv.last_message_at,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        )
        for conv, repo_name in rows
    ]


def get_conversation_detail(
    db: Session, *, conversation_id: UUID, user_id: UUID
) -> ConversationDetail:
    conv, repo = _get_conversation_for_user(
        db, conversation_id=conversation_id, user_id=user_id
    )
    messages = list(
        db.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.conversation_id == conv.id,
                ChatMessage.role.in_([ChatRole.USER.value, ChatRole.ASSISTANT.value]),
            )
            .order_by(ChatMessage.created_at.asc())
        ).all()
    )
    msg_ids = [m.id for m in messages]
    run_ids = [m.run_id for m in messages if m.run_id is not None]

    citations_by_msg: dict[UUID, list[ChatCitationResponse]] = {}
    if msg_ids:
        cites = db.scalars(
            select(ChatCitation)
            .where(ChatCitation.message_id.in_(msg_ids))
            .order_by(ChatCitation.rank.asc(), ChatCitation.citation_id.asc())
        ).all()
        for c in cites:
            if c.message_id is not None:
                citations_by_msg.setdefault(c.message_id, []).append(_to_citation_response(c))

    metrics_by_run: dict[UUID, ChatRunMetricsResponse] = {}
    if run_ids:
        metrics_rows = db.scalars(
            select(ChatRunMetrics).where(ChatRunMetrics.run_id.in_(run_ids))
        ).all()
        for mr in metrics_rows:
            metrics_by_run[mr.run_id] = _to_metrics_response(mr)

    feedback_by_msg: dict[UUID, ChatFeedbackResponse] = {}
    if msg_ids:
        fb_rows = db.scalars(
            select(ChatFeedback).where(
                ChatFeedback.message_id.in_(msg_ids),
                ChatFeedback.user_id == user_id,
            )
        ).all()
        for fb in fb_rows:
            feedback_by_msg[fb.message_id] = _to_feedback_response(fb)

    latest_run = db.scalar(
        select(ChatRun)
        .where(ChatRun.conversation_id == conv.id)
        .order_by(ChatRun.created_at.desc())
        .limit(1)
    )
    latest_run_metrics = (
        db.scalar(select(ChatRunMetrics).where(ChatRunMetrics.run_id == latest_run.id))
        if latest_run
        else None
    )

    return ConversationDetail(
        id=conv.id,
        workspace_id=conv.workspace_id,
        repository_id=conv.repository_id,
        repository_name=repo.name,
        user_id=conv.user_id,
        title=conv.title,
        summary=conv.summary,
        message_count=conv.message_count,
        last_message_at=conv.last_message_at,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[
            ChatMessageResponse(
                id=m.id,
                conversation_id=m.conversation_id,
                run_id=m.run_id,
                role=ChatRole(m.role),
                content=m.content,
                is_partial=m.is_partial,
                citations=citations_by_msg.get(m.id, []),
                metrics=metrics_by_run.get(m.run_id) if m.run_id else None,
                feedback=feedback_by_msg.get(m.id),
                created_at=m.created_at,
            )
            for m in messages
        ],
        latest_run=(
            to_chat_run_response(latest_run, metrics=latest_run_metrics)
            if latest_run
            else None
        ),
    )


def rename_conversation(
    db: Session, *, conversation_id: UUID, user_id: UUID, title: str
) -> ConversationSummary:
    conv, repo = _get_conversation_for_user(
        db,
        conversation_id=conversation_id,
        user_id=user_id,
        require_owner_or_admin=True,
    )
    conv.title = title
    db.commit()
    db.refresh(conv)
    return ConversationSummary(
        id=conv.id,
        workspace_id=conv.workspace_id,
        repository_id=conv.repository_id,
        repository_name=repo.name,
        user_id=conv.user_id,
        title=conv.title,
        message_count=conv.message_count,
        last_message_at=conv.last_message_at,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def delete_conversation(db: Session, *, conversation_id: UUID, user_id: UUID) -> None:
    conv, _ = _get_conversation_for_user(
        db,
        conversation_id=conversation_id,
        user_id=user_id,
        require_owner_or_admin=True,
    )
    active_runs = db.scalars(
        select(ChatRun).where(
            ChatRun.conversation_id == conv.id,
            ChatRun.status.in_([ChatRunStatus.QUEUED.value, ChatRunStatus.RUNNING.value]),
        )
    ).all()
    for active in active_runs:
        request_chat_run_cancel(active.id)

    run_ids = list(db.scalars(select(ChatRun.id).where(ChatRun.conversation_id == conv.id)).all())
    msg_ids = list(
        db.scalars(select(ChatMessage.id).where(ChatMessage.conversation_id == conv.id)).all()
    )
    if msg_ids:
        db.execute(delete(ChatFeedback).where(ChatFeedback.message_id.in_(msg_ids)))
        db.execute(delete(ChatCitation).where(ChatCitation.message_id.in_(msg_ids)))
    if run_ids:
        db.execute(delete(ChatRunMetrics).where(ChatRunMetrics.run_id.in_(run_ids)))
        db.execute(delete(ChatRunEventMetadata).where(ChatRunEventMetadata.run_id.in_(run_ids)))
    # Break circular ChatRun <-> ChatMessage references before deleting messages and runs
    for r in db.scalars(select(ChatRun).where(ChatRun.conversation_id == conv.id)).all():
        r.user_message_id = None
        r.assistant_message_id = None
    db.flush()
    db.execute(delete(ChatMessage).where(ChatMessage.conversation_id == conv.id))
    db.execute(delete(ChatRun).where(ChatRun.conversation_id == conv.id))
    db.delete(conv)
    db.commit()


# --- Durable Chat Run Creation, Execution, Cancellation, Retry & Feedback ---


def create_chat_run(
    db: Session,
    *,
    user: User,
    payload: ChatRunCreateRequest,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> ChatRunResponse:
    """Validate permissions, persist user message + QUEUED run, and enqueue chat worker."""
    cfg = settings or get_settings()
    repo = get_repository_for_user(
        db, repo_id=payload.repository_id, user_id=user.id, min_role=WorkspaceRole.VIEWER
    )
    if not repo.current_index_version or repo.chunk_count <= 0:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="REPOSITORY_NOT_INDEXED",
            message="Parse and index this repository before starting an AI chat.",
        )

    if payload.conversation_id is not None:
        conv, _ = _get_conversation_for_user(
            db, conversation_id=payload.conversation_id, user_id=user.id
        )
        if conv.repository_id != repo.id:
            raise APIError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="CONVERSATION_REPOSITORY_MISMATCH",
                message="Conversation does not belong to the specified repository.",
            )
    else:
        conv = Conversation(
            workspace_id=repo.workspace_id,
            repository_id=repo.id,
            user_id=user.id,
            title=_auto_title(payload.question),
        )
        db.add(conv)
        db.flush()

    (
        ws_provider,
        ws_fallback,
        ws_model,
        ws_mode,
        ws_top_k,
        ws_cand_limit,
        ws_budget,
    ) = _resolve_workspace_defaults(db, workspace_id=repo.workspace_id, cfg=cfg)

    selected_provider: LLMProviderName = payload.provider or ws_provider
    default_models: dict[LLMProviderName, str] = {
        "gemini": cfg.gemini_model,
        "openai": cfg.openai_model,
        "ollama": cfg.ollama_model,
    }
    if payload.model and payload.model.strip():
        selected_model = payload.model.strip()
    elif payload.provider is not None and payload.provider != ws_provider:
        selected_model = default_models[selected_provider]
    else:
        selected_model = ws_model or default_models[selected_provider]

    rs = payload.retrieval_settings
    effective_mode: RetrievalMode = rs.mode or ws_mode
    retrieval_config = {
        "mode": effective_mode,
        "top_k": rs.top_k or ws_top_k,
        "candidate_limit": rs.candidate_limit or ws_cand_limit,
        "context_token_budget": rs.context_token_budget or ws_budget,
        "enable_reranker": rs.enable_reranker,
        "enable_graph_expansion": bool(rs.enable_graph_expansion),
        "branch": rs.branch,
        "languages": list(rs.languages),
        "file_paths": list(rs.file_paths),
        "path_prefix": rs.path_prefix,
        "response_style": rs.response_style,
        "fallback_provider": ws_fallback,
    }

    now = _utcnow()
    run_id = uuid4()
    # Atomically reserve conservative max request cost against the global monthly budget
    # BEFORE persisting or queueing the run so simultaneous requests cannot exceed the cap.
    reserve_llm_budget(
        db,
        idempotency_key=f"chat_run:{run_id}",
        operation_type="chat_run",
        provider=selected_provider,
        model=selected_model,
        workspace_id=repo.workspace_id,
        max_input_tokens=int(retrieval_config["context_token_budget"])
        + cfg.chat_history_token_budget
        + 1000,
        max_output_tokens=cfg.llm_max_output_tokens,
        settings=cfg,
        now=now,
    )

    run = ChatRun(
        id=run_id,
        conversation_id=conv.id,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        user_id=user.id,
        status=ChatRunStatus.QUEUED.value,
        trace_id=uuid4().hex,
        llm_provider=selected_provider,
        llm_model=selected_model,
        retrieval_config=retrieval_config,
        commit_sha=repo.commit_sha,
        chunk_index_version=repo.current_index_version,
        vector_index_version=repo.vector_index_version,
        bm25_index_version=repo.bm25_index_version,
    )
    db.add(run)
    db.flush()

    user_msg = ChatMessage(
        conversation_id=conv.id,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        user_id=user.id,
        run_id=run.id,
        role=ChatRole.USER.value,
        content=payload.question,
    )
    db.add(user_msg)
    db.flush()

    run.user_message_id = user_msg.id
    conv.message_count = int(conv.message_count) + 1
    conv.last_message_at = now
    conv.updated_at = now

    event_meta = ChatRunEventMetadata(
        run_id=run.id,
        stream_key=chat_stream_key(run.id),
    )
    db.add(event_meta)
    db.commit()
    db.refresh(run)

    stream_id, seq = publish_chat_event(
        run_id=run.id,
        event_type="status",
        payload={
            "status": ChatRunStatus.QUEUED.value,
            "stage": "queued",
            "message": "Chat run queued for background worker execution.",
        },
    )
    if stream_id:
        event_meta.last_stream_id = stream_id
        event_meta.last_sequence = seq
        event_meta.total_events_published += 1
        event_meta.last_event_type = "status"
        db.commit()

    dispatcher = dispatch_task or _dispatch_chat_task
    task_id = dispatcher(run.id)
    if task_id:
        run.celery_task_id = task_id
        db.commit()
        db.refresh(run)

    return to_chat_run_response(run)


def _record_event_meta(
    db: Session,
    event_meta: ChatRunEventMetadata | None,
    *,
    stream_id: str | None,
    seq: int,
    event_type: str,
) -> None:
    if event_meta is None:
        return
    if stream_id:
        event_meta.last_stream_id = stream_id
    if seq > 0:
        event_meta.last_sequence = max(event_meta.last_sequence, seq)
    event_meta.total_events_published += 1
    event_meta.last_event_type = event_type


def execute_chat_run(
    db: Session,
    *,
    run_id: UUID,
    llm_router: LLMRouter | None = None,
    embedder: BaseEmbedder | None = None,
    reranker: BaseReranker | None = None,
    settings: Settings | None = None,
) -> ChatRun:
    """Durable Celery-worker chat execution pipeline (Stage 4 retrieval -> Context -> LLM -> SSE).

    Idempotent: re-running on a terminal run is a safe no-op (never duplicates LLM calls).
    """
    cfg = settings or get_settings()
    run = db.get(ChatRun, run_id)
    if run is None:
        raise ValueError(f"Chat run {run_id} not found.")

    if ChatRunStatus(run.status) in TERMINAL_CHAT_RUN_STATES:
        return run

    event_meta = db.scalar(
        select(ChatRunEventMetadata).where(ChatRunEventMetadata.run_id == run.id)
    )
    conv = db.get(Conversation, run.conversation_id)
    repo = db.get(Repository, run.repository_id)
    user_msg = db.get(ChatMessage, run.user_message_id) if run.user_message_id else None

    if conv is None or repo is None or user_msg is None:
        release_llm_budget_reservation(db, idempotency_key=f"chat_run:{run.id}")
        run.status = ChatRunStatus.FAILED.value
        run.error_code = "CHAT_CONTEXT_MISSING"
        run.error_message = "Conversation, repository, or user prompt no longer exists."
        run.completed_at = _utcnow()
        db.commit()
        publish_chat_event(
            run_id=run.id,
            event_type="error",
            payload={
                "code": run.error_code,
                "message": run.error_message,
                "first_token_emitted": False,
                "partial_saved": False,
            },
        )
        return run

    total_start = time.perf_counter()
    retrieval_latency_ms = 0.0
    generation_latency_ms = 0.0
    retrieved_chunk_count = 0
    context_chunk_count = 0
    usage = LLMUsage()
    provider_error_count = 0
    partial_tokens: list[str] = []
    budget_lease_token: str | None = None

    def _is_cancelled() -> bool:
        if is_chat_run_cancelled_in_redis(run.id):
            return True
        db.refresh(run)
        return run.cancelled_at is not None or run.status == ChatRunStatus.CANCELLED.value

    def _emit(event_type: str, payload: dict) -> None:
        sid, seq = publish_chat_event(run_id=run.id, event_type=event_type, payload=payload)
        _record_event_meta(db, event_meta, stream_id=sid, seq=seq, event_type=event_type)

    rc = dict(run.retrieval_config or {})
    mode: RetrievalMode = cast(RetrievalMode, rc.get("mode") or cfg.chat_default_retrieval_mode)
    top_k = int(rc.get("top_k") or cfg.chat_default_top_k)
    candidate_limit = int(rc.get("candidate_limit") or cfg.chat_default_candidate_limit)
    token_budget = int(rc.get("context_token_budget") or cfg.chat_context_token_budget)
    response_style: ResponseStyle = (
        "detailed" if rc.get("response_style") == "detailed" else "concise"
    )
    fallback_setting = str(rc.get("fallback_provider") or cfg.llm_fallback_provider)
    fallback_provider: LLMProviderName | None = (
        None
        if fallback_setting == "none"
        else cast(LLMProviderName, fallback_setting)
    )

    try:
        if _is_cancelled():
            raise LLMCancelledError(provider=run.llm_provider)

        # 1. Mark RUNNING
        now = _utcnow()
        run.status = ChatRunStatus.RUNNING.value
        run.started_at = run.started_at or now
        run.heartbeat_at = now
        run.error_code = None
        run.error_message = None
        db.commit()

        _emit(
            "status",
            {
                "status": ChatRunStatus.RUNNING.value,
                "stage": "retrieving",
                "message": f"Retrieving relevant code chunks using {mode}...",
            },
        )

        # 2. Reuse existing Stage 4 retrieval engine directly (zero duplicate search logic!)
        t_ret = time.perf_counter()
        search_req = RetrievalRequest(
            query=user_msg.content,
            mode=mode,
            top_k=top_k,
            candidate_limit=candidate_limit,
            enable_reranker=rc.get("enable_reranker"),
            filters=RetrievalFiltersRequest(
                branch=rc.get("branch"),
                languages=list(rc.get("languages") or []),
                file_paths=list(rc.get("file_paths") or []),
                path_prefix=rc.get("path_prefix"),
            ),
        )
        search_res = search_repository(
            db,
            repo_id=repo.id,
            user_id=run.user_id,
            request=search_req,
            embedder=embedder,
            reranker=reranker,
            settings=cfg,
        )
        retrieval_latency_ms = round((time.perf_counter() - t_ret) * 1000.0, 2)
        retrieved_chunk_count = len(search_res.results)

        run.commit_sha = search_res.commit_sha
        run.chunk_index_version = search_res.current_index_version
        run.vector_index_version = search_res.vector_index_version or None
        run.bm25_index_version = search_res.bm25_index_version or None
        run.heartbeat_at = _utcnow()

        if _is_cancelled():
            raise LLMCancelledError(provider=run.llm_provider)

        # 2b. Optional Stage 6 Graph-Enhanced RAG expansion (safe fallback on missing/stale/error)
        enable_graph = bool(rc.get("enable_graph_expansion", cfg.graph_expansion_default_enabled))
        if enable_graph:
            _emit(
                "status",
                {
                    "status": ChatRunStatus.RUNNING.value,
                    "stage": "expanding_graph",
                    "message": "Expanding retrieved chunks with architecture graph neighbors...",
                },
            )
        graph_outcome = expand_retrieved_chunks_with_graph(
            db,
            repository=repo,
            retrieved_chunks=search_res.results,
            enable_graph_expansion=enable_graph,
            allowed_languages=list(rc.get("languages") or []) or None,
            allowed_branch=rc.get("branch"),
            path_prefix=rc.get("path_prefix"),
            settings=cfg,
        )

        # 3. Context Assembly Engine (dedup, secret redaction, budget, [E1]..[En] evidence IDs)
        assembled = assemble_chat_context(
            repository_id=str(repo.id),
            retrieved_chunks=graph_outcome.merged_chunks,
            commit_sha=search_res.commit_sha,
            chunk_index_version=search_res.current_index_version,
            token_budget=token_budget,
            graph_provenance_by_chunk_id=graph_outcome.provenance_by_chunk_id,
        )
        context_chunk_count = assembled.included_count
        assembled.audit_metadata["graph_expansion"] = {
            "enabled": enable_graph,
            "status": graph_outcome.status,
            "graph_version_used": graph_outcome.graph_version_used,
            "original_chunk_count": graph_outcome.original_chunk_count,
            "expanded_chunk_count": graph_outcome.graph_expanded_chunk_count,
            "nodes_visited": graph_outcome.nodes_visited,
            "edges_traversed": graph_outcome.edges_traversed,
            "traversal_latency_ms": graph_outcome.traversal_latency_ms,
            "warnings": graph_outcome.warnings,
        }
        run.assembled_context_metadata = assembled.audit_metadata
        db.commit()

        # Publish evidence citations before tokens stream so UI can link [E1] live
        _emit(
            "citations",
            {
                "retrieval_ms": retrieval_latency_ms,
                "citations": [
                    {
                        "citation_id": ev.evidence_id,
                        "chunk_id": ev.chunk_id,
                        "repository_id": ev.repository_id,
                        "file_id": ev.file_id,
                        "file_path": ev.file_path,
                        "symbol_name": ev.symbol_name,
                        "language": ev.language,
                        "start_line": ev.start_line,
                        "end_line": ev.end_line,
                        "snippet": ev.content,
                        "commit_sha": ev.commit_sha,
                        "chunk_index_version": ev.chunk_index_version,
                        "rank": ev.rank,
                        "citation_location": _citation_location(
                            ev.file_path, ev.start_line, ev.end_line
                        ),
                    }
                    for ev in assembled.evidence_items
                ],
            },
        )

        # 4. Load bounded prior conversation history (excluding current user message)
        prior_rows = list(
            db.scalars(
                select(ChatMessage)
                .where(
                    ChatMessage.conversation_id == conv.id,
                    ChatMessage.id != user_msg.id,
                    ChatMessage.created_at <= user_msg.created_at,
                )
                .order_by(ChatMessage.created_at.asc())
            ).all()
        )
        history_pairs: list[tuple[Literal["user", "assistant"], str]] = [
            (cast(Literal["user", "assistant"], m.role), m.content)
            for m in prior_rows
            if m.role in ("user", "assistant")
        ]

        llm_messages = build_grounded_messages(
            repository_name=repo.name,
            question=user_msg.content,
            assembled_context=assembled,
            history_messages=history_pairs,
            conversation_summary=conv.summary,
            response_style=response_style,
            history_max_messages=cfg.chat_history_max_messages,
            history_token_budget=cfg.chat_history_token_budget,
        )

        _emit(
            "status",
            {
                "status": ChatRunStatus.RUNNING.value,
                "stage": "generating",
                "message": (
                    f"Generating grounded answer via {run.llm_provider} ({run.llm_model})..."
                ),
            },
        )

        # 5. Ensure atomic budget reservation exists & acquire execution fencing lease
        # BEFORE invoking hosted LLM (prevents cancel/worker races & stale-worker writes)
        est_input_tokens = max(
            1, sum(len(m.content) for m in llm_messages) // 4
        )
        try:
            budget_handle = reserve_llm_budget(
                db,
                idempotency_key=f"chat_run:{run.id}",
                operation_type="chat_run",
                provider=run.llm_provider,
                model=run.llm_model,
                workspace_id=repo.workspace_id,
                max_input_tokens=est_input_tokens + 256,
                max_output_tokens=cfg.llm_max_output_tokens,
                settings=cfg,
            )
            if not budget_handle.bypassed:
                budget_lease_token = mark_llm_budget_execution_started(
                    db,
                    idempotency_key=f"chat_run:{run.id}",
                    lease_token=budget_handle.lease_token,
                )
                if budget_lease_token is None:
                    raise LLMCancelledError(
                        "Chat run reservation was released or cancelled before execution.",
                        provider=run.llm_provider,
                    )
        except APIError as budget_exc:
            run.status = ChatRunStatus.FAILED.value
            run.error_code = budget_exc.code
            run.error_message = budget_exc.message[:300]
            run.completed_at = _utcnow()
            db.commit()
            _emit(
                "error",
                {
                    "status": ChatRunStatus.FAILED.value,
                    "code": budget_exc.code,
                    "message": budget_exc.message[:300],
                    "first_token_emitted": False,
                    "partial_saved": False,
                },
            )
            db.commit()
            db.refresh(run)
            return run

        # 6. Stream from provider-independent LLMRouter with strict pre-first-token fallback
        router = llm_router or build_llm_router(cfg)
        t_gen = time.perf_counter()
        stream_state, chunk_iter = router.stream_with_fallback(
            llm_messages,
            primary_provider=cast(LLMProviderName, run.llm_provider),
            primary_model=run.llm_model,
            fallback_provider=fallback_provider,
            temperature=0.2,
            max_tokens=cfg.llm_max_output_tokens,
            timeout_seconds=cfg.llm_timeout_seconds,
            cancel_check=_is_cancelled,
        )

        last_hb = time.perf_counter()
        for chunk in chunk_iter:
            if chunk.delta:
                partial_tokens.append(chunk.delta)
                if not run.first_token_emitted:
                    run.first_token_emitted = True
                    run.llm_provider = stream_state.active_provider
                    run.llm_model = stream_state.active_model
                    run.fallback_used = stream_state.fallback_used
                    run.fallback_from_provider = stream_state.fallback_from_provider
                    db.commit()
                _emit(
                    "token",
                    {
                        "delta": chunk.delta,
                        "provider": stream_state.active_provider,
                        "model": stream_state.active_model,
                    },
                )
            if chunk.usage is not None:
                usage = chunk.usage
            if time.perf_counter() - last_hb > 3.0:
                run.heartbeat_at = _utcnow()
                db.commit()
                if budget_lease_token is not None:
                    renew_llm_budget_reservation_lease(
                        db,
                        idempotency_key=f"chat_run:{run.id}",
                        lease_token=budget_lease_token,
                    )
                last_hb = time.perf_counter()

        generation_latency_ms = round((time.perf_counter() - t_gen) * 1000.0, 2)
        provider_error_count = stream_state.provider_error_count

        # 6. Validate citations strictly against retrieved evidence (strip invented IDs!)
        raw_answer = "".join(partial_tokens).strip()
        if not raw_answer:
            raw_answer = (
                "I could not generate an answer from the retrieved repository evidence."
            )
        safe_raw_answer = redact_secrets_in_text(raw_answer)
        citation_result = validate_and_sanitize_citations(
            answer_text=safe_raw_answer,
            evidence_by_id=assembled.evidence_by_id,
            include_unreferenced_evidence=False,
        )

        # Record any stripped invalid citation IDs in audit metadata
        audit_meta = dict(run.assembled_context_metadata or {})
        audit_meta["referenced_citation_ids"] = citation_result.referenced_ids
        audit_meta["rejected_invalid_citation_ids"] = citation_result.invalid_ids
        run.assembled_context_metadata = audit_meta

        # 7. Persist assistant message, validated citations, metrics, and rolling summary
        now_done = _utcnow()
        assistant_msg = ChatMessage(
            conversation_id=conv.id,
            workspace_id=repo.workspace_id,
            repository_id=repo.id,
            user_id=None,
            run_id=run.id,
            role=ChatRole.ASSISTANT.value,
            content=citation_result.sanitized_answer,
            is_partial=False,
        )
        db.add(assistant_msg)
        db.flush()

        persisted_citations: list[ChatCitation] = []
        for vc in citation_result.citations:
            c_row = ChatCitation(
                run_id=run.id,
                message_id=assistant_msg.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                file_id=UUID(vc.file_id) if vc.file_id else None,
                chunk_id=UUID(vc.chunk_id),
                citation_id=vc.citation_id,
                file_path=vc.file_path,
                symbol_name=vc.symbol_name,
                language=vc.language,
                start_line=vc.start_line,
                end_line=vc.end_line,
                snippet=vc.snippet,
                commit_sha=vc.commit_sha,
                chunk_index_version=vc.chunk_index_version,
                rank=vc.rank,
                is_referenced_in_answer=vc.is_referenced_in_answer,
            )
            db.add(c_row)
            persisted_citations.append(c_row)

        total_duration_ms = round((time.perf_counter() - total_start) * 1000.0, 2)
        est_cost = estimate_cost_from_pricing_json(
            model=stream_state.active_model,
            usage=usage,
            pricing_json=cfg.llm_pricing_json,
        )
        metrics_row = ChatRunMetrics(
            run_id=run.id,
            workspace_id=repo.workspace_id,
            repository_id=repo.id,
            llm_provider=stream_state.active_provider,
            llm_model=stream_state.active_model,
            retrieval_mode=search_res.effective_mode,
            retrieved_chunk_count=retrieved_chunk_count,
            context_chunk_count=context_chunk_count,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            usage_source=usage.source,
            retrieval_latency_ms=retrieval_latency_ms,
            generation_latency_ms=generation_latency_ms,
            total_duration_ms=total_duration_ms,
            estimated_cost_usd=est_cost,
            provider_error_count=provider_error_count,
            original_retrieved_chunk_count=graph_outcome.original_chunk_count,
            graph_expanded_chunk_count=graph_outcome.graph_expanded_chunk_count,
            graph_traversal_latency_ms=(
                graph_outcome.traversal_latency_ms if enable_graph else None
            ),
            graph_nodes_visited=graph_outcome.nodes_visited,
            graph_edges_traversed=graph_outcome.edges_traversed,
            graph_expansion_status=graph_outcome.status,
            graph_version_used=graph_outcome.graph_version_used,
            graph_warnings=list(graph_outcome.warnings),
        )
        db.add(metrics_row)

        run.assistant_message_id = assistant_msg.id
        run.llm_provider = stream_state.active_provider
        run.llm_model = stream_state.active_model
        run.fallback_used = stream_state.fallback_used
        run.fallback_from_provider = stream_state.fallback_from_provider
        run.status = ChatRunStatus.COMPLETED.value
        run.completed_at = now_done
        run.heartbeat_at = now_done

        conv.message_count = int(conv.message_count) + 1
        conv.last_message_at = now_done
        conv.updated_at = now_done
        conv.summary = update_conversation_summary(
            existing_summary=conv.summary,
            user_question=user_msg.content,
            assistant_answer=citation_result.sanitized_answer,
        )
        db.commit()
        settle_llm_budget_reservation(
            db,
            idempotency_key=f"chat_run:{run.id}",
            model=stream_state.active_model,
            lease_token=budget_lease_token,
            usage=usage,
            partial_output_chars=len(raw_answer),
            estimated_input_tokens=est_input_tokens,
            settings=cfg,
        )
        db.refresh(run)

        metrics_payload = _to_metrics_response(metrics_row).model_dump(mode="json")
        _emit("metrics", {"metrics": metrics_payload})
        _emit(
            "done",
            {
                "status": ChatRunStatus.COMPLETED.value,
                "assistant_message_id": str(assistant_msg.id),
                "content": citation_result.sanitized_answer,
                "citations": [
                    _to_citation_response(c).model_dump(mode="json")
                    for c in persisted_citations
                ],
                "llm_provider": run.llm_provider,
                "llm_model": run.llm_model,
                "fallback_used": run.fallback_used,
                "rejected_invalid_citation_ids": citation_result.invalid_ids,
                "metrics": metrics_payload,
            },
        )
        db.commit()
        clear_chat_run_cancel(run.id)
        db.refresh(run)
        return run

    except LLMCancelledError:
        now_cancel = _utcnow()
        partial_text = redact_secrets_in_text("".join(partial_tokens).strip())
        partial_saved = False
        if partial_text:
            partial_msg = ChatMessage(
                conversation_id=conv.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                run_id=run.id,
                role=ChatRole.ASSISTANT.value,
                content=partial_text,
                is_partial=True,
            )
            db.add(partial_msg)
            db.flush()
            run.assistant_message_id = partial_msg.id
            conv.message_count = int(conv.message_count) + 1
            conv.last_message_at = now_cancel
            partial_saved = True

        total_duration_ms = round((time.perf_counter() - total_start) * 1000.0, 2)
        db.add(
            ChatRunMetrics(
                run_id=run.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                llm_provider=run.llm_provider,
                llm_model=run.llm_model,
                retrieval_mode=mode,
                retrieved_chunk_count=retrieved_chunk_count,
                context_chunk_count=context_chunk_count,
                retrieval_latency_ms=retrieval_latency_ms,
                generation_latency_ms=generation_latency_ms,
                total_duration_ms=total_duration_ms,
                provider_error_count=provider_error_count,
            )
        )
        run.status = ChatRunStatus.CANCELLED.value
        run.cancelled_at = run.cancelled_at or now_cancel
        run.completed_at = now_cancel
        db.commit()
        if partial_text or run.first_token_emitted:
            settle_llm_budget_reservation(
                db,
                idempotency_key=f"chat_run:{run.id}",
                model=run.llm_model,
                lease_token=budget_lease_token,
                usage=usage if usage.source == "provider_reported" else None,
                partial_output_chars=len(partial_text),
                estimated_input_tokens=max(1, len(user_msg.content) // 4),
                settings=cfg,
            )
        else:
            release_llm_budget_reservation(
                db,
                idempotency_key=f"chat_run:{run.id}",
                lease_token=budget_lease_token,
            )
        _emit(
            "cancelled",
            {
                "status": ChatRunStatus.CANCELLED.value,
                "partial_saved": partial_saved,
                "assistant_message_id": (
                    str(run.assistant_message_id) if run.assistant_message_id else None
                ),
            },
        )
        db.commit()
        clear_chat_run_cancel(run.id)
        db.refresh(run)
        return run

    except LLMStreamInterruptedError as exc:
        now_err = _utcnow()
        partial_text = redact_secrets_in_text(
            (exc.partial_content or "".join(partial_tokens)).strip()
        )
        partial_saved = False
        if partial_text:
            partial_msg = ChatMessage(
                conversation_id=conv.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                run_id=run.id,
                role=ChatRole.ASSISTANT.value,
                content=partial_text,
                is_partial=True,
            )
            db.add(partial_msg)
            db.flush()
            run.assistant_message_id = partial_msg.id
            conv.message_count = int(conv.message_count) + 1
            conv.last_message_at = now_err
            partial_saved = True

        safe_err = redact_secrets_in_text(str(exc))[:300]
        total_duration_ms = round((time.perf_counter() - total_start) * 1000.0, 2)
        db.add(
            ChatRunMetrics(
                run_id=run.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                llm_provider=run.llm_provider,
                llm_model=run.llm_model,
                retrieval_mode=mode,
                retrieved_chunk_count=retrieved_chunk_count,
                context_chunk_count=context_chunk_count,
                retrieval_latency_ms=retrieval_latency_ms,
                generation_latency_ms=generation_latency_ms,
                total_duration_ms=total_duration_ms,
                provider_error_count=max(1, provider_error_count),
            )
        )
        run.status = ChatRunStatus.FAILED.value
        run.first_token_emitted = True
        run.error_code = exc.code
        run.error_message = safe_err
        run.completed_at = now_err
        db.commit()
        settle_llm_budget_reservation(
            db,
            idempotency_key=f"chat_run:{run.id}",
            model=run.llm_model,
            lease_token=budget_lease_token,
            usage=usage if usage.source == "provider_reported" else None,
            partial_output_chars=max(1, len(partial_text)),
            estimated_input_tokens=max(1, len(user_msg.content) // 4),
            settings=cfg,
        )
        _emit(
            "error",
            {
                "status": ChatRunStatus.FAILED.value,
                "code": exc.code,
                "message": safe_err,
                "first_token_emitted": True,
                "partial_saved": partial_saved,
                "assistant_message_id": (
                    str(run.assistant_message_id) if run.assistant_message_id else None
                ),
            },
        )
        db.commit()
        db.refresh(run)
        return run

    except (LLMError, APIError, Exception) as exc:
        now_fail = _utcnow()
        err_code = getattr(exc, "code", None) or exc.__class__.__name__.upper()[:60]
        raw_msg = getattr(exc, "message", None) or str(exc) or "Chat execution failed."
        safe_msg = redact_secrets_in_text(str(raw_msg))[:300]
        total_duration_ms = round((time.perf_counter() - total_start) * 1000.0, 2)
        db.add(
            ChatRunMetrics(
                run_id=run.id,
                workspace_id=repo.workspace_id,
                repository_id=repo.id,
                llm_provider=run.llm_provider,
                llm_model=run.llm_model,
                retrieval_mode=mode,
                retrieved_chunk_count=retrieved_chunk_count,
                context_chunk_count=context_chunk_count,
                retrieval_latency_ms=retrieval_latency_ms,
                generation_latency_ms=generation_latency_ms,
                total_duration_ms=total_duration_ms,
                provider_error_count=max(1, provider_error_count),
            )
        )
        run.status = ChatRunStatus.FAILED.value
        run.error_code = str(err_code)[:64]
        run.error_message = safe_msg
        run.completed_at = now_fail
        db.commit()
        if run.first_token_emitted and partial_tokens:
            settle_llm_budget_reservation(
                db,
                idempotency_key=f"chat_run:{run.id}",
                model=run.llm_model,
                lease_token=budget_lease_token,
                usage=usage if usage.source == "provider_reported" else None,
                partial_output_chars=len("".join(partial_tokens)),
                estimated_input_tokens=max(1, len(user_msg.content) // 4),
                settings=cfg,
            )
        else:
            release_llm_budget_reservation(
                db,
                idempotency_key=f"chat_run:{run.id}",
                lease_token=budget_lease_token,
            )
        _emit(
            "error",
            {
                "status": ChatRunStatus.FAILED.value,
                "code": run.error_code,
                "message": safe_msg,
                "first_token_emitted": run.first_token_emitted,
                "partial_saved": False,
            },
        )
        db.commit()
        db.refresh(run)
        return run


def cancel_chat_run(db: Session, *, run_id: UUID, user_id: UUID) -> ChatRunResponse:
    run = get_chat_run_for_user(
        db, run_id=run_id, user_id=user_id, require_owner_or_admin=True
    )
    if ChatRunStatus(run.status) in TERMINAL_CHAT_RUN_STATES:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="CHAT_RUN_ALREADY_TERMINAL",
            message=f"Chat run is already in terminal state '{run.status}'.",
        )
    request_chat_run_cancel(run.id)
    now = _utcnow()
    run.cancelled_at = now
    if run.status == ChatRunStatus.QUEUED.value:
        run.status = ChatRunStatus.CANCELLED.value
        run.completed_at = now
        # Release reservation ONLY if no worker has already started calling the LLM.
        release_llm_budget_reservation(
            db,
            idempotency_key=f"chat_run:{run.id}",
            only_if_not_started=True,
        )
        publish_chat_event(
            run_id=run.id,
            event_type="cancelled",
            payload={
                "status": ChatRunStatus.CANCELLED.value,
                "partial_saved": False,
            },
        )
    else:
        publish_chat_event(
            run_id=run.id,
            event_type="status",
            payload={
                "status": run.status,
                "stage": "cancelling",
                "message": "Cancellation requested; stopping generation...",
            },
        )
    db.commit()
    db.refresh(run)
    return to_chat_run_response(run)


def retry_chat_run(
    db: Session,
    *,
    run_id: UUID,
    user: User,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> ChatRunResponse:
    """Retry a failed/cancelled run or regenerate a completed run reusing the original prompt."""
    cfg = settings or get_settings()
    prev = get_chat_run_for_user(
        db, run_id=run_id, user_id=user.id, require_owner_or_admin=True
    )
    if ChatRunStatus(prev.status) not in TERMINAL_CHAT_RUN_STATES:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="CHAT_RUN_STILL_ACTIVE",
            message="Cancel or wait for the active run to finish before retrying.",
        )
    if prev.user_message_id is None:
        raise APIError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="ORIGINAL_MESSAGE_MISSING",
            message="Original user message for this chat run could not be found.",
        )

    repo = get_repository_for_user(
        db, repo_id=prev.repository_id, user_id=user.id, min_role=WorkspaceRole.VIEWER
    )
    new_run = ChatRun(
        conversation_id=prev.conversation_id,
        workspace_id=prev.workspace_id,
        repository_id=prev.repository_id,
        user_id=user.id,
        user_message_id=prev.user_message_id,
        status=ChatRunStatus.QUEUED.value,
        trace_id=uuid4().hex,
        llm_provider=prev.llm_provider,
        llm_model=prev.llm_model,
        retrieval_config=dict(prev.retrieval_config or {}),
        commit_sha=repo.commit_sha,
        chunk_index_version=repo.current_index_version,
        vector_index_version=repo.vector_index_version,
        bm25_index_version=repo.bm25_index_version,
        retry_count=prev.retry_count + 1,
    )
    db.add(new_run)
    db.flush()

    event_meta = ChatRunEventMetadata(
        run_id=new_run.id,
        stream_key=chat_stream_key(new_run.id),
    )
    db.add(event_meta)
    db.commit()
    db.refresh(new_run)

    publish_chat_event(
        run_id=new_run.id,
        event_type="status",
        payload={
            "status": ChatRunStatus.QUEUED.value,
            "stage": "queued",
            "message": f"Retry #{new_run.retry_count} queued.",
        },
    )

    dispatcher = dispatch_task or _dispatch_chat_task
    task_id = dispatcher(new_run.id)
    if task_id:
        new_run.celery_task_id = task_id
        db.commit()
        db.refresh(new_run)
    _ = cfg
    return to_chat_run_response(new_run)


def submit_message_feedback(
    db: Session,
    *,
    message_id: UUID,
    user: User,
    payload: ChatFeedbackRequest,
) -> ChatFeedbackResponse:
    msg = db.get(ChatMessage, message_id)
    if msg is None or msg.role != ChatRole.ASSISTANT.value:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="ASSISTANT_MESSAGE_NOT_FOUND",
            message="Assistant message not found.",
        )
    get_membership_or_404(
        db, workspace_id=msg.workspace_id, user_id=user.id, min_role=WorkspaceRole.VIEWER
    )
    existing = db.scalar(
        select(ChatFeedback).where(
            ChatFeedback.message_id == msg.id,
            ChatFeedback.user_id == user.id,
        )
    )
    cleaned_comment = (payload.comment or "").strip() or None
    if existing is not None:
        existing.rating = payload.rating.value
        existing.comment = cleaned_comment
        db.commit()
        db.refresh(existing)
        return _to_feedback_response(existing)

    fb = ChatFeedback(
        message_id=msg.id,
        conversation_id=msg.conversation_id,
        workspace_id=msg.workspace_id,
        user_id=user.id,
        rating=payload.rating.value,
        comment=cleaned_comment,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)
    return _to_feedback_response(fb)
