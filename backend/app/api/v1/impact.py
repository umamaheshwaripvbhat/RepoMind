"""Stage 7 Change-Impact Analysis REST & SSE endpoints (repository-scoped)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import SessionLocal, get_db
from app.models.impact import (
    TERMINAL_IMPACT_ANALYSIS_STATES,
    ChangeImpactAnalysis,
    ImpactAnalysisStatus,
    ImpactLevel,
    ImpactType,
)
from app.schemas.auth import MessageResponse
from app.schemas.impact import (
    ImpactAnalysisApisResponse,
    ImpactAnalysisDetailResponse,
    ImpactAnalysisItemsResponse,
    ImpactAnalysisListResponse,
    ImpactAnalysisRequest,
    ImpactAnalysisResponse,
    ImpactAnalysisTestsResponse,
)
from app.services.impact import (
    cancel_impact_analysis,
    create_impact_analysis,
    delete_impact_analysis,
    get_impact_analysis_detail,
    list_impact_analyses,
    list_impact_apis,
    list_impact_items,
    list_impact_tests,
    read_impact_events,
)

router = APIRouter(
    prefix="/repos/{repo_id}/impact-analyses",
    tags=["impact-analysis"],
)


@router.post(
    "",
    response_model=ImpactAnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Create and queue a Change-Impact Analysis (requires MEMBER+)",
)
def post_impact_analysis(
    repo_id: UUID,
    payload: ImpactAnalysisRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisResponse:
    return create_impact_analysis(
        db, repository_id=repo_id, user=auth.user, request=payload
    )


@router.get(
    "",
    response_model=ImpactAnalysisListResponse,
    summary="List repository Change-Impact Analysis history (requires VIEWER+)",
)
def get_impact_analyses(
    repo_id: UUID,
    status_filter: ImpactAnalysisStatus | None = Query(default=None, alias="status"),
    revision: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisListResponse:
    return list_impact_analyses(
        db,
        repository_id=repo_id,
        user=auth.user,
        status_filter=status_filter,
        revision=revision,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{analysis_id}",
    response_model=ImpactAnalysisDetailResponse,
    summary="Get full Change-Impact Analysis report and dependency subgraph",
)
def get_impact_analysis(
    repo_id: UUID,
    analysis_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisDetailResponse:
    return get_impact_analysis_detail(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )


@router.get(
    "/{analysis_id}/items",
    response_model=ImpactAnalysisItemsResponse,
    summary="List filtered and paginated affected components for an analysis",
)
def get_impact_items(
    repo_id: UUID,
    analysis_id: UUID,
    impact_level: ImpactLevel | None = Query(default=None),
    impact_type: ImpactType | None = Query(default=None),
    node_type: str | None = Query(default=None, max_length=32),
    file_path: str | None = Query(default=None, max_length=256),
    q: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisItemsResponse:
    return list_impact_items(
        db,
        repository_id=repo_id,
        analysis_id=analysis_id,
        user=auth.user,
        impact_level=impact_level,
        impact_type=impact_type,
        node_type=node_type,
        file_path=file_path,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{analysis_id}/tests",
    response_model=ImpactAnalysisTestsResponse,
    summary="List evidence-backed regression test recommendations",
)
def get_impact_tests(
    repo_id: UUID,
    analysis_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisTestsResponse:
    return list_impact_tests(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )


@router.get(
    "/{analysis_id}/apis",
    response_model=ImpactAnalysisApisResponse,
    summary="List statically identifiable affected API endpoints and exported interfaces",
)
def get_impact_apis(
    repo_id: UUID,
    analysis_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisApisResponse:
    return list_impact_apis(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )


@router.post(
    "/{analysis_id}/cancel",
    response_model=ImpactAnalysisResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Cancel a queued or running Change-Impact Analysis (requires MEMBER+)",
)
def post_cancel_impact_analysis(
    repo_id: UUID,
    analysis_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ImpactAnalysisResponse:
    return cancel_impact_analysis(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )


@router.delete(
    "/{analysis_id}",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Delete a Change-Impact Analysis report (requires ADMIN or OWNER)",
)
def delete_impact_analysis_route(
    repo_id: UUID,
    analysis_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    delete_impact_analysis(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )
    return MessageResponse(status="ok", message="Change-impact analysis deleted.")


@router.get(
    "/{analysis_id}/events",
    summary="Stream Stage 7 Change-Impact Analysis progress via Server-Sent Events",
)
async def stream_impact_events(
    repo_id: UUID,
    analysis_id: UUID,
    last_event_id_query: str | None = Query(default=None, alias="last_event_id"),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # Verify workspace membership & analysis ownership before opening SSE stream
    initial_detail = get_impact_analysis_detail(
        db, repository_id=repo_id, analysis_id=analysis_id, user=auth.user
    )
    cursor = last_event_id_header or last_event_id_query

    async def _event_generator() -> AsyncIterator[str]:
        nonlocal cursor
        emitted_terminal = False
        for _ in range(180):
            events = read_impact_events(analysis_id, last_event_id=cursor)
            for ev in events:
                cursor = ev.event_id
                payload = ev.model_dump(mode="json")
                event_name = (
                    "done" if ev.status in TERMINAL_IMPACT_ANALYSIS_STATES else "progress"
                )
                yield (
                    f"id: {ev.event_id}\n"
                    f"event: {event_name}\n"
                    f"data: {json.dumps(payload)}\n\n"
                )
                if ev.status in TERMINAL_IMPACT_ANALYSIS_STATES:
                    emitted_terminal = True
                    return

            # Fallback DB state check if analysis already reached terminal state
            check_db = SessionLocal()
            try:
                fresh = check_db.get(ChangeImpactAnalysis, analysis_id)
                if fresh and ImpactAnalysisStatus(fresh.status) in TERMINAL_IMPACT_ANALYSIS_STATES:
                    if not emitted_terminal:
                        fallback_payload = {
                            "event_id": f"db-{fresh.id}",
                            "sequence": 999,
                            "analysis_id": str(fresh.id),
                            "repository_id": str(fresh.repository_id),
                            "status": fresh.status,
                            "stage": fresh.current_stage,
                            "progress_pct": fresh.progress_pct,
                            "message": fresh.error_message or f"Analysis {fresh.status.lower()}.",
                            "error_message": fresh.error_message,
                            "timestamp": (fresh.completed_at or fresh.updated_at)
                            .isoformat()
                            .replace("+00:00", "Z"),
                        }
                        yield (
                            f"id: db-{fresh.id}\n"
                            f"event: done\n"
                            f"data: {json.dumps(fallback_payload)}\n\n"
                        )
                    return
            finally:
                check_db.close()

            yield ": heartbeat\n\n"
            await asyncio.sleep(0.5)

    _ = initial_detail
    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
