"""Ingestion job status, Redis-backed SSE progress stream, cancellation, and retry endpoints."""

import asyncio
from collections.abc import AsyncGenerator
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import SessionLocal, get_db
from app.models.repository import TERMINAL_JOB_STATES, IndexingJob, JobState
from app.schemas.repository import IndexingJobResponse
from app.services.job_events import format_sse_event, read_job_stream_events
from app.services.repository_service import (
    cancel_ingestion_job,
    get_job_for_user,
    retry_ingestion_job,
    to_job_response,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get(
    "/{job_id}",
    response_model=IndexingJobResponse,
    summary="Get current status and progress of an ingestion job",
)
def get_job_status(
    job_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingJobResponse:
    job = get_job_for_user(db, job_id=job_id, user_id=auth.user.id)
    return to_job_response(job)


@router.get(
    "/{job_id}/events",
    summary="Stream live Redis-backed ingestion progress updates via Server-Sent Events",
)
async def stream_job_events(
    job_id: UUID,
    request: Request,
    last_event_id_query: str | None = Query(default=None, alias="last_event_id"),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # Enforce workspace permission before opening SSE stream
    initial_job = get_job_for_user(db, job_id=job_id, user_id=auth.user.id)
    initial_snapshot = to_job_response(initial_job).model_dump(mode="json")
    initial_is_terminal = JobState(initial_job.state) in TERMINAL_JOB_STATES

    cursor = last_event_id_header or last_event_id_query or "0-0"

    async def event_generator() -> AsyncGenerator[str, None]:
        nonlocal cursor
        fallback_seq = 0

        # Always send current durable DB snapshot first so reconnects are immediately accurate
        snapshot_event_id = f"snap_{initial_snapshot['id'][:8]}_0"
        yield format_sse_event(
            event="status",
            event_id=snapshot_event_id,
            data={
                "event_id": snapshot_event_id,
                "sequence": fallback_seq,
                "job_id": initial_snapshot["id"],
                "repository_id": initial_snapshot["repository_id"],
                "state": initial_snapshot["state"],
                "progress_pct": initial_snapshot["progress_pct"],
                "files_discovered": initial_snapshot["files_discovered"],
                "files_scanned": initial_snapshot["files_scanned"],
                "error_message": initial_snapshot["error_message"],
                "timestamp": initial_snapshot["updated_at"],
            },
        )
        if initial_is_terminal:
            yield format_sse_event(
                event="done",
                event_id=snapshot_event_id,
                data={"state": initial_snapshot["state"]},
            )
            return

        idle_ticks = 0
        while not await request.is_disconnected():
            events = await asyncio.to_thread(
                read_job_stream_events,
                job_id,
                last_id=cursor,
                block_ms=1000,
            )

            if events:
                idle_ticks = 0
                for stream_id, payload in events:
                    cursor = stream_id
                    fallback_seq = max(fallback_seq, int(payload.get("sequence", 0)))
                    yield format_sse_event(
                        event="progress",
                        data=payload,
                        event_id=stream_id,
                    )
                    if payload.get("state") in {s.value for s in TERMINAL_JOB_STATES}:
                        yield format_sse_event(
                            event="done",
                            data={"state": payload["state"]},
                            event_id=stream_id,
                        )
                        return
            else:
                idle_ticks += 1
                # Periodically check DB state as durable fallback if Redis missed/expired
                if idle_ticks % 2 == 0:
                    poll_db = SessionLocal()
                    try:
                        fresh = poll_db.get(IndexingJob, job_id)
                        if fresh is None:
                            return
                        fresh_data = to_job_response(fresh).model_dump(mode="json")
                        fallback_seq += 1
                        poll_event_id = f"poll_{fresh_data['id'][:8]}_{fallback_seq}"
                        yield format_sse_event(
                            event="progress",
                            event_id=poll_event_id,
                            data={
                                "event_id": poll_event_id,
                                "sequence": fallback_seq,
                                "job_id": fresh_data["id"],
                                "repository_id": fresh_data["repository_id"],
                                "state": fresh_data["state"],
                                "progress_pct": fresh_data["progress_pct"],
                                "files_discovered": fresh_data["files_discovered"],
                                "files_scanned": fresh_data["files_scanned"],
                                "error_message": fresh_data["error_message"],
                                "timestamp": fresh_data["updated_at"],
                            },
                        )
                        if JobState(fresh.state) in TERMINAL_JOB_STATES:
                            yield format_sse_event(
                                event="done",
                                event_id=poll_event_id,
                                data={"state": fresh.state},
                            )
                            return
                    finally:
                        poll_db.close()
                else:
                    yield ": keepalive\n\n"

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
    "/{job_id}/cancel",
    response_model=IndexingJobResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Cooperatively cancel an active or queued ingestion job",
)
def post_cancel_job(
    job_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingJobResponse:
    return cancel_ingestion_job(db, job_id=job_id, user_id=auth.user.id)


@router.post(
    "/{job_id}/retry",
    response_model=IndexingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Retry a failed or cancelled ingestion job",
)
def post_retry_job(
    job_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingJobResponse:
    return retry_ingestion_job(db, job_id=job_id, user=auth.user)
