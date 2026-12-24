"""Stage 5 REST & SSE endpoints for AI conversations, durable chat runs, citations & providers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import SessionLocal, get_db
from app.models.chat import (
    TERMINAL_CHAT_RUN_STATES,
    ChatCitation,
    ChatMessage,
    ChatRun,
    ChatRunEventMetadata,
    ChatRunMetrics,
    ChatRunStatus,
)
from app.schemas.auth import MessageResponse
from app.schemas.chat import (
    ChatConfigurationResponse,
    ChatConfigurationUpdateRequest,
    ChatFeedbackRequest,
    ChatFeedbackResponse,
    ChatProviderInfoResponse,
    ChatRunCreateRequest,
    ChatRunResponse,
    ConversationCreateRequest,
    ConversationDetail,
    ConversationSummary,
    ConversationUpdateRequest,
)
from app.services.chat_events import (
    format_chat_sse,
    normalize_stream_cursor,
    read_chat_stream_events,
)
from app.services.chat_service import (
    _to_citation_response,
    _to_metrics_response,
    cancel_chat_run,
    create_chat_run,
    create_conversation,
    delete_conversation,
    get_chat_configuration,
    get_chat_run_for_user,
    get_conversation_detail,
    list_conversations,
    rename_conversation,
    retry_chat_run,
    submit_message_feedback,
    to_chat_run_response,
    update_chat_configuration,
)

router = APIRouter(tags=["chat"])


# --- Conversation Management ---


@router.post(
    "/conversations",
    response_model=ConversationSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Create a new repository-scoped AI chat conversation",
)
def post_create_conversation(
    payload: ConversationCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ConversationSummary:
    return create_conversation(db, user=auth.user, payload=payload)


@router.get(
    "/conversations",
    response_model=list[ConversationSummary],
    summary="List conversations for the current user in a workspace",
)
def get_list_conversations(
    workspace_id: UUID = Query(...),
    repository_id: UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[ConversationSummary]:
    return list_conversations(
        db,
        user_id=auth.user.id,
        workspace_id=workspace_id,
        repository_id=repository_id,
        query=q,
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    summary="Load full conversation history, validated citations, metrics, and feedback",
)
def get_conversation(
    conversation_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ConversationDetail:
    return get_conversation_detail(db, conversation_id=conversation_id, user_id=auth.user.id)


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationSummary,
    dependencies=[Depends(enforce_csrf)],
    summary="Rename a conversation",
)
def patch_conversation(
    conversation_id: UUID,
    payload: ConversationUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ConversationSummary:
    return rename_conversation(
        db,
        conversation_id=conversation_id,
        user_id=auth.user.id,
        title=payload.title,
    )


@router.delete(
    "/conversations/{conversation_id}",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Delete a conversation and cancel any active runs",
)
def remove_conversation(
    conversation_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    delete_conversation(db, conversation_id=conversation_id, user_id=auth.user.id)
    return MessageResponse(status="ok", message="Conversation deleted.")


# --- Durable Chat Execution & SSE Streaming ---


@router.post(
    "/chat/runs",
    response_model=ChatRunResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Create a durable AI chat execution run and enqueue it on the chat worker",
)
def post_create_chat_run(
    payload: ChatRunCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatRunResponse:
    return create_chat_run(db, user=auth.user, payload=payload)


@router.get(
    "/chat/runs/{run_id}",
    response_model=ChatRunResponse,
    summary="Fetch durable status, provider metadata, versions, and metrics for a chat run",
)
def get_chat_run(
    run_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatRunResponse:
    run = get_chat_run_for_user(db, run_id=run_id, user_id=auth.user.id)
    metrics = db.scalar(select(ChatRunMetrics).where(ChatRunMetrics.run_id == run.id))
    return to_chat_run_response(run, metrics=metrics)


def _build_terminal_recovery_event(
    db: Session, run: ChatRun
) -> tuple[str, dict]:
    """Recover terminal SSE payload directly from PostgreSQL if Redis stream expired.

    Uses `ChatRunEventMetadata.last_sequence + 1` so sequence numbers remain strictly
    monotonically increasing per run even across Redis TTL expiry / DB recovery.
    """
    ts = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    event_meta = db.scalar(
        select(ChatRunEventMetadata).where(ChatRunEventMetadata.run_id == run.id)
    )
    next_seq = (event_meta.last_sequence + 1) if event_meta else 1
    recovery_event_id = f"rec-{run.id.hex[:12]}-{next_seq}"
    metrics_row = db.scalar(select(ChatRunMetrics).where(ChatRunMetrics.run_id == run.id))
    metrics_payload = (
        _to_metrics_response(metrics_row).model_dump(mode="json") if metrics_row else None
    )
    if run.status == ChatRunStatus.COMPLETED.value:
        assistant_msg = (
            db.get(ChatMessage, run.assistant_message_id)
            if run.assistant_message_id
            else None
        )
        cites = list(
            db.scalars(
                select(ChatCitation)
                .where(ChatCitation.run_id == run.id)
                .order_by(ChatCitation.rank.asc())
            ).all()
        )
        return (
            "done",
            {
                "event_id": recovery_event_id,
                "sequence": next_seq,
                "run_id": str(run.id),
                "type": "done",
                "timestamp": ts,
                "status": run.status,
                "assistant_message_id": (
                    str(run.assistant_message_id) if run.assistant_message_id else None
                ),
                "content": assistant_msg.content if assistant_msg else "",
                "citations": [_to_citation_response(c).model_dump(mode="json") for c in cites],
                "llm_provider": run.llm_provider,
                "llm_model": run.llm_model,
                "fallback_used": run.fallback_used,
                "metrics": metrics_payload,
            },
        )
    if run.status == ChatRunStatus.CANCELLED.value:
        return (
            "cancelled",
            {
                "event_id": recovery_event_id,
                "sequence": next_seq,
                "run_id": str(run.id),
                "type": "cancelled",
                "timestamp": ts,
                "status": run.status,
                "partial_saved": run.assistant_message_id is not None,
                "assistant_message_id": (
                    str(run.assistant_message_id) if run.assistant_message_id else None
                ),
            },
        )
    return (
        "error",
        {
            "event_id": recovery_event_id,
            "sequence": next_seq,
            "run_id": str(run.id),
            "type": "error",
            "timestamp": ts,
            "status": run.status,
            "code": run.error_code or "CHAT_RUN_FAILED",
            "message": run.error_message or "Chat execution failed.",
            "first_token_emitted": run.first_token_emitted,
            "partial_saved": run.assistant_message_id is not None,
            "assistant_message_id": (
                str(run.assistant_message_id) if run.assistant_message_id else None
            ),
        },
    )


@router.get(
    "/chat/runs/{run_id}/events",
    summary="Stream worker-published chat execution events over SSE from Redis Streams",
)
async def stream_chat_run_events(
    run_id: UUID,
    request: Request,
    last_event_id_query: str | None = Query(default=None, alias="last_event_id"),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    initial_run = get_chat_run_for_user(db, run_id=run_id, user_id=auth.user.id)
    initial_terminal = ChatRunStatus(initial_run.status) in TERMINAL_CHAT_RUN_STATES
    initial_meta = db.scalar(
        select(ChatRunEventMetadata).where(ChatRunEventMetadata.run_id == run_id)
    )
    recovery_pair = _build_terminal_recovery_event(db, initial_run) if initial_terminal else None
    raw_last_event_id = last_event_id_header or last_event_id_query
    cursor = normalize_stream_cursor(raw_last_event_id)
    already_acked_terminal = bool(
        initial_terminal
        and raw_last_event_id
        and (
            (initial_meta and initial_meta.last_stream_id == raw_last_event_id)
            or (recovery_pair and recovery_pair[1]["event_id"] == raw_last_event_id)
        )
    )

    async def event_generator() -> AsyncGenerator[str, None]:
        nonlocal cursor
        emitted_terminal = False

        if already_acked_terminal:
            return

        # First drain any retained Redis Stream events after cursor (Last-Event-ID replay!)
        initial_events = await asyncio.to_thread(
            read_chat_stream_events,
            run_id,
            last_id=cursor,
            block_ms=10,
            count=500,
        )
        for stream_id, evt_type, payload in initial_events:
            cursor = stream_id
            yield format_chat_sse(evt_type, payload, event_id=stream_id)
            if evt_type in ("done", "cancelled", "error"):
                emitted_terminal = True
                return

        # If the run was already terminal and Redis had no terminal event (e.g. TTL expired),
        # recover cleanly from PostgreSQL without re-running the LLM.
        if initial_terminal and not emitted_terminal and recovery_pair is not None:
            evt_type, payload = recovery_pair
            yield format_chat_sse(evt_type, payload, event_id=payload["event_id"])
            return

        idle_ticks = 0
        while not await request.is_disconnected():
            events = await asyncio.to_thread(
                read_chat_stream_events,
                run_id,
                last_id=cursor,
                block_ms=1000,
                count=100,
            )
            if events:
                idle_ticks = 0
                for stream_id, evt_type, payload in events:
                    cursor = stream_id
                    yield format_chat_sse(evt_type, payload, event_id=stream_id)
                    if evt_type in ("done", "cancelled", "error"):
                        return
            else:
                idle_ticks += 1
                if idle_ticks % 2 == 0:
                    poll_db = SessionLocal()
                    try:
                        fresh = poll_db.get(ChatRun, run_id)
                        if fresh is None:
                            return
                        if ChatRunStatus(fresh.status) in TERMINAL_CHAT_RUN_STATES:
                            evt_type, payload = _build_terminal_recovery_event(poll_db, fresh)
                            yield format_chat_sse(
                                evt_type, payload, event_id=payload["event_id"]
                            )
                            return
                    finally:
                        poll_db.close()

                # Standard SSE keep-alive comment: keeps proxies open without emitting
                # an application event or mutating the browser's Last-Event-ID cursor.
                yield ": heartbeat\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/chat/runs/{run_id}/cancel",
    response_model=ChatRunResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Cooperatively cancel an active or queued chat run",
)
def post_cancel_chat_run(
    run_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatRunResponse:
    return cancel_chat_run(db, run_id=run_id, user_id=auth.user.id)


@router.post(
    "/chat/runs/{run_id}/retry",
    response_model=ChatRunResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Retry a failed/cancelled chat run or regenerate a response",
)
def post_retry_chat_run(
    run_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatRunResponse:
    return retry_chat_run(db, run_id=run_id, user=auth.user)


# --- Feedback & Provider Configuration ---


@router.post(
    "/chat/messages/{message_id}/feedback",
    response_model=ChatFeedbackResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Submit or update thumbs-up / thumbs-down feedback on an assistant message",
)
def post_message_feedback(
    message_id: UUID,
    payload: ChatFeedbackRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatFeedbackResponse:
    return submit_message_feedback(db, message_id=message_id, user=auth.user, payload=payload)


@router.get(
    "/chat/configuration",
    response_model=ChatConfigurationResponse,
    summary="Inspect effective LLM provider, retrieval defaults, and provider availability",
)
def get_configuration(
    workspace_id: UUID | None = Query(default=None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatConfigurationResponse:
    return get_chat_configuration(db, user_id=auth.user.id, workspace_id=workspace_id)


@router.patch(
    "/chat/configuration",
    response_model=ChatConfigurationResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Update workspace default LLM provider, fallback, model & retrieval settings (Admin+)",
)
def patch_configuration(
    payload: ChatConfigurationUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ChatConfigurationResponse:
    return update_chat_configuration(db, user=auth.user, payload=payload)


@router.get(
    "/chat/providers",
    response_model=list[ChatProviderInfoResponse],
    summary="List configured LLM providers and their availability (never exposes API keys)",
)
def get_providers(
    workspace_id: UUID | None = Query(default=None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[ChatProviderInfoResponse]:
    cfg = get_chat_configuration(db, user_id=auth.user.id, workspace_id=workspace_id)
    return cfg.providers
