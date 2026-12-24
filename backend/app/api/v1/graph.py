"""Stage 6 Architecture Graph & Graph-Enhanced RAG FastAPI endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import default_rate_limiter, get_client_ip
from app.models.graph import GraphNodeType, GraphRelationshipType
from app.schemas.graph import (
    GraphBuildJobSchema,
    GraphEdgeListResponse,
    GraphExpansionRequest,
    GraphExpansionResponse,
    GraphNeighborResponse,
    GraphNodeDetailResponse,
    GraphNodeListResponse,
    GraphOverviewResponse,
    GraphRebuildRequest,
    GraphRebuildResponse,
    GraphStatistics,
    GraphTraversalDirection,
)
from app.services.graph import (
    cancel_graph_build_job,
    expand_repository_graph,
    get_graph_node_detail,
    get_graph_node_neighbors,
    get_graph_overview,
    get_graph_statistics,
    list_graph_edges,
    list_graph_nodes,
    trigger_graph_rebuild,
)
from app.services.graph.graph_storage import to_build_job_schema

router = APIRouter(tags=["Architecture Graph"])


@router.get(
    "/repos/{repository_id}/graph",
    response_model=GraphOverviewResponse,
    summary="Return active architecture graph version, build status, counts, and statistics",
)
def read_repository_graph(
    repository_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphOverviewResponse:
    return get_graph_overview(db, repository_id=repository_id, user_id=auth.user.id)


@router.get(
    "/repos/{repository_id}/graph/nodes",
    response_model=GraphNodeListResponse,
    summary="Search and filter nodes in the active repository architecture graph",
)
def read_graph_nodes(
    repository_id: UUID,
    q: str | None = Query(default=None, max_length=200),
    node_type: list[GraphNodeType] | None = Query(default=None),
    language: list[str] | None = Query(default=None),
    file_path: str | None = Query(default=None, max_length=300),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphNodeListResponse:
    return list_graph_nodes(
        db,
        repository_id=repository_id,
        user_id=auth.user.id,
        query=q,
        node_types=node_type,
        languages=language,
        file_path=file_path,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/repos/{repository_id}/graph/nodes/{node_id}",
    response_model=GraphNodeDetailResponse,
    summary="Inspect a single architecture graph node and its incident relationships",
)
def read_graph_node_detail(
    repository_id: UUID,
    node_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphNodeDetailResponse:
    return get_graph_node_detail(
        db, repository_id=repository_id, user_id=auth.user.id, node_id=node_id
    )


@router.get(
    "/repos/{repository_id}/graph/nodes/{node_id}/neighbors",
    response_model=GraphNeighborResponse,
    summary="Run bounded multi-hop neighborhood traversal around an architecture graph node",
)
def read_graph_node_neighbors(
    repository_id: UUID,
    node_id: str,
    direction: GraphTraversalDirection = Query(default="both"),
    relation_type: list[GraphRelationshipType] | None = Query(default=None),
    node_type: list[GraphNodeType] | None = Query(default=None),
    max_depth: int = Query(default=1, ge=1, le=4),
    max_nodes: int = Query(default=40, ge=1, le=200),
    min_confidence: float = Query(default=0.0, ge=0.0, le=1.0),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphNeighborResponse:
    return get_graph_node_neighbors(
        db,
        repository_id=repository_id,
        user_id=auth.user.id,
        node_id=node_id,
        direction=direction,
        relation_types=relation_type,
        node_types=node_type,
        max_depth=max_depth,
        max_nodes=max_nodes,
        min_confidence=min_confidence,
    )


@router.get(
    "/repos/{repository_id}/graph/edges",
    response_model=GraphEdgeListResponse,
    summary="Query and paginate edges in the active repository architecture graph",
)
def read_graph_edges(
    repository_id: UUID,
    source_node_id: str | None = Query(default=None, max_length=64),
    target_node_id: str | None = Query(default=None, max_length=64),
    relation_type: list[GraphRelationshipType] | None = Query(default=None),
    min_confidence: float = Query(default=0.0, ge=0.0, le=1.0),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphEdgeListResponse:
    return list_graph_edges(
        db,
        repository_id=repository_id,
        user_id=auth.user.id,
        source_node_id=source_node_id,
        target_node_id=target_node_id,
        relation_types=relation_type,
        min_confidence=min_confidence,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/repos/{repository_id}/graph/statistics",
    response_model=GraphStatistics,
    summary="Return active architecture graph statistics for a repository",
)
def read_graph_statistics(
    repository_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphStatistics:
    return get_graph_statistics(db, repository_id=repository_id, user_id=auth.user.id)


@router.post(
    "/repos/{repository_id}/graph/rebuild",
    response_model=GraphRebuildResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Enqueue an asynchronous Celery architecture graph build for a parsed repository",
)
def post_graph_rebuild(
    repository_id: UUID,
    request: Request,
    payload: GraphRebuildRequest | None = None,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphRebuildResponse:
    cfg = get_settings()
    default_rate_limiter.check(
        bucket="graph_rebuild",
        identifier=f"{auth.user.id}:{get_client_ip(request)}",
        limit=cfg.rate_limit_graph_rebuild_per_minute,
        window_seconds=60,
    )
    req = payload or GraphRebuildRequest()
    return trigger_graph_rebuild(
        db,
        repository_id=repository_id,
        user=auth.user,
        force_rebuild=req.force_rebuild,
    )


@router.post(
    "/repos/{repository_id}/graph/jobs/{job_id}/cancel",
    response_model=GraphBuildJobSchema,
    dependencies=[Depends(enforce_csrf)],
    summary="Cancel an active architecture graph build job",
)
def post_cancel_graph_job(
    repository_id: UUID,
    job_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphBuildJobSchema:
    job = cancel_graph_build_job(db, repository_id=repository_id, job_id=job_id, user=auth.user)
    return to_build_job_schema(job)


@router.post(
    "/repos/{repository_id}/graph/expand",
    response_model=GraphExpansionResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Run bounded architecture graph expansion from seed nodes or seed chunks",
)
def post_graph_expand(
    repository_id: UUID,
    payload: GraphExpansionRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> GraphExpansionResponse:
    cfg = get_settings()
    default_rate_limiter.check(
        bucket="graph_expand",
        identifier=f"{auth.user.id}:{get_client_ip(request)}",
        limit=cfg.rate_limit_graph_expand_per_minute,
        window_seconds=60,
    )
    return expand_repository_graph(
        db,
        repository_id=repository_id,
        user_id=auth.user.id,
        payload=payload,
        settings=cfg,
    )
