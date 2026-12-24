"""Workspace-isolated Stage 6 Architecture Graph orchestration and API service."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.core.secret_scanner import redact_secrets_in_text
from app.models.graph import (
    TERMINAL_GRAPH_BUILD_STATES,
    GraphBuildJob,
    GraphBuildStatus,
    GraphIndexVersion,
    GraphNodeType,
    GraphRelationshipType,
    GraphVersionStatus,
)
from app.models.parsing import CodeSymbol, FileImport, SymbolRelationship
from app.models.repository import Repository, RepositoryFile
from app.models.user import User
from app.models.workspace import WorkspaceRole
from app.schemas.graph import (
    GraphEdgeListResponse,
    GraphExpansionRequest,
    GraphExpansionResponse,
    GraphNeighborResponse,
    GraphNodeDetailResponse,
    GraphNodeListResponse,
    GraphOverviewResponse,
    GraphRebuildResponse,
    GraphStatistics,
    GraphTraversalDirection,
)
from app.services.graph.graph_builder import build_repository_multidigraph
from app.services.graph.graph_expansion import execute_graph_expansion_api
from app.services.graph.graph_statistics import (
    cache_graph_statistics,
    compute_graph_statistics,
    get_cached_graph_statistics,
)
from app.services.graph.graph_storage import (
    get_graph_node_by_id,
    get_graph_nodes_by_ids,
    persist_built_graph_version,
    query_graph_edges,
    query_graph_nodes,
    to_build_job_schema,
    to_edge_schema,
    to_node_schema,
    to_version_schema,
)
from app.services.graph.graph_traversal import traverse_neighborhood
from app.services.graph.graph_versioning import (
    atomically_publish_graph_version,
    compute_repository_source_revision,
    generate_graph_version_key,
    get_active_graph_version,
    get_compatible_published_graph_version,
)
from app.services.repository_service import TransientIngestionError, get_repository_for_user

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _dispatch_graph_build_task(job_id: UUID) -> str | None:
    from app.workers.tasks import build_repository_graph_task

    try:
        async_result = build_repository_graph_task.apply_async(
            args=[str(job_id)],
            queue="indexing",
        )
        return str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery graph build task: %s", exc.__class__.__name__)
        return None


def _get_active_graph_build_job(db: Session, repository_id: UUID) -> GraphBuildJob | None:
    terminal_vals = [s.value for s in TERMINAL_GRAPH_BUILD_STATES]
    return db.scalar(
        select(GraphBuildJob)
        .where(
            GraphBuildJob.repository_id == repository_id,
            GraphBuildJob.status.notin_(terminal_vals),
        )
        .order_by(GraphBuildJob.created_at.desc())
        .limit(1)
    )


def _get_latest_graph_build_job(db: Session, repository_id: UUID) -> GraphBuildJob | None:
    return db.scalar(
        select(GraphBuildJob)
        .where(GraphBuildJob.repository_id == repository_id)
        .order_by(GraphBuildJob.created_at.desc())
        .limit(1)
    )


def _load_non_excluded_files(db: Session, repository_id: UUID) -> list[RepositoryFile]:
    return list(
        db.scalars(
            select(RepositoryFile)
            .where(
                RepositoryFile.repository_id == repository_id,
                RepositoryFile.is_excluded.is_(False),
            )
            .order_by(RepositoryFile.file_path.asc())
        ).all()
    )


def trigger_graph_rebuild(
    db: Session,
    *,
    repository_id: UUID,
    user: User,
    force_rebuild: bool = False,
    dispatch_task: Callable[[UUID], str | None] | None = None,
) -> GraphRebuildResponse:
    """Validate permissions & Stage 3 parse status, prevent duplicate active builds, and enqueue."""
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )
    if not repo.current_index_version:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="REPOSITORY_NOT_PARSED",
            message="Complete Stage 3 AST parsing before building the architecture graph.",
        )

    active_job = _get_active_graph_build_job(db, repo.id)
    if active_job is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="GRAPH_BUILD_IN_PROGRESS",
            message="An architecture graph build is already running for this repository.",
            details={"job_id": str(active_job.id), "status": active_job.status},
        )

    files = _load_non_excluded_files(db, repo.id)
    current_rev = compute_repository_source_revision(repo, files)
    active_version, is_stale, _ = get_compatible_published_graph_version(
        db, repository=repo, current_source_revision=current_rev
    )
    if active_version is not None and not is_stale and not force_rebuild:
        latest_job = _get_latest_graph_build_job(db, repo.id)
        if latest_job is not None:
            return GraphRebuildResponse(
                repository_id=repo.id,
                job=to_build_job_schema(latest_job),
                already_up_to_date=True,
                message=(
                    f"Architecture graph {active_version.version_key} is already up to date "
                    f"for revision {current_rev}."
                ),
            )

    job = GraphBuildJob(
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        triggered_by_user_id=user.id,
        source_revision=current_rev,
        force_rebuild=force_rebuild,
        status=GraphBuildStatus.QUEUED.value,
        progress_pct=0,
        current_stage=GraphBuildStatus.QUEUED.value,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    dispatcher = dispatch_task or _dispatch_graph_build_task
    task_id = dispatcher(job.id)
    if task_id:
        job.celery_task_id = task_id
        db.commit()
        db.refresh(job)

    return GraphRebuildResponse(
        repository_id=repo.id,
        job=to_build_job_schema(job),
        already_up_to_date=False,
        message="Architecture graph build queued.",
    )


def cancel_graph_build_job(
    db: Session,
    *,
    repository_id: UUID,
    job_id: UUID,
    user: User,
) -> GraphBuildJob:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )
    job = db.get(GraphBuildJob, job_id)
    if job is None or job.repository_id != repo.id:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="GRAPH_JOB_NOT_FOUND",
            message="Graph build job not found.",
        )
    if GraphBuildStatus(job.status) in TERMINAL_GRAPH_BUILD_STATES:
        return job

    now = _utcnow()
    job.status = GraphBuildStatus.CANCELLED.value
    job.current_stage = GraphBuildStatus.CANCELLED.value
    job.cancelled_at = now
    job.completed_at = now
    db.commit()
    db.refresh(job)
    return job


def execute_graph_build_job(
    db: Session,
    *,
    job_id: UUID,
    source_overrides: dict[str, str] | None = None,
    settings: Settings | None = None,
) -> GraphBuildJob:
    """Durable Celery worker pipeline constructing, validating, and atomically publishing a graph.

    Failure isolation invariant:
    If any step fails or is cancelled, the staging GraphIndexVersion is marked `FAILED`
    (never activated) so the previously published active graph remains intact and usable.
    """
    cfg = settings or get_settings()
    job = db.get(GraphBuildJob, job_id)
    if job is None:
        raise ValueError(f"GraphBuildJob {job_id} not found.")
    if GraphBuildStatus(job.status) in TERMINAL_GRAPH_BUILD_STATES:
        return job

    repo = db.get(Repository, job.repository_id)
    if repo is None:
        job.status = GraphBuildStatus.FAILED.value
        job.current_stage = GraphBuildStatus.FAILED.value
        job.error_code = "REPOSITORY_NOT_FOUND"
        job.error_message = "Associated repository no longer exists."
        job.completed_at = _utcnow()
        db.commit()
        return job

    if not repo.current_index_version:
        job.status = GraphBuildStatus.FAILED.value
        job.current_stage = GraphBuildStatus.FAILED.value
        job.error_code = "REPOSITORY_NOT_PARSED"
        job.error_message = "Repository must be parsed (Stage 3) before building a graph."
        job.completed_at = _utcnow()
        db.commit()
        return job

    t_start = time.perf_counter()
    staging_version: GraphIndexVersion | None = None

    def _set_stage(st: GraphBuildStatus, pct: int) -> None:
        db.refresh(job)
        if job.cancelled_at is not None or job.status == GraphBuildStatus.CANCELLED.value:
            raise _GraphBuildCancelled()
        job.status = st.value
        job.current_stage = st.value
        job.progress_pct = pct
        db.commit()

    try:
        job.started_at = job.started_at or _utcnow()
        _set_stage(GraphBuildStatus.LOADING_PARSED_DATA, 10)

        files = _load_non_excluded_files(db, repo.id)
        source_revision = compute_repository_source_revision(repo, files)
        job.source_revision = source_revision

        symbols = list(
            db.scalars(
                select(CodeSymbol).where(
                    CodeSymbol.repository_id == repo.id,
                    CodeSymbol.workspace_id == repo.workspace_id,
                    CodeSymbol.index_version == repo.current_index_version,
                )
            ).all()
        )
        imports = list(
            db.scalars(
                select(FileImport).where(
                    FileImport.repository_id == repo.id,
                    FileImport.workspace_id == repo.workspace_id,
                    FileImport.index_version == repo.current_index_version,
                )
            ).all()
        )
        relationships = list(
            db.scalars(
                select(SymbolRelationship).where(
                    SymbolRelationship.repository_id == repo.id,
                    SymbolRelationship.workspace_id == repo.workspace_id,
                    SymbolRelationship.index_version == repo.current_index_version,
                )
            ).all()
        )

        # Create staging version (is_active=False) while keeping previous active version live!
        version_key = generate_graph_version_key()
        staging_version = GraphIndexVersion(
            version_key=version_key,
            repository_id=repo.id,
            workspace_id=repo.workspace_id,
            source_revision=source_revision,
            chunk_index_version=repo.current_index_version,
            graph_schema_version=cfg.graph_schema_version,
            build_status=GraphVersionStatus.BUILDING.value,
            is_active=False,
        )
        db.add(staging_version)
        db.flush()
        job.graph_version_id = staging_version.id
        db.commit()

        _set_stage(GraphBuildStatus.BUILDING_NODES, 30)

        # Strictly test-only deterministic failure injection (impossible in dev/prod)
        if (
            cfg.app_env == "test"
            and os.getenv("APP_ENV", "").strip().lower() == "test"
        ):
            fail_sentinel = os.getenv("REPOMIND_TEST_FAIL_GRAPH_BUILD_SENTINEL", "").strip()
            if fail_sentinel and Path(fail_sentinel).exists():
                raise RuntimeError("Injected test-only graph build failure")

        _set_stage(GraphBuildStatus.RESOLVING_IMPORTS, 45)
        _set_stage(GraphBuildStatus.RESOLVING_RELATIONSHIPS, 60)

        built = build_repository_multidigraph(
            repository=repo,
            source_revision=source_revision,
            files=files,
            symbols=symbols,
            imports=imports,
            relationships=relationships,
            source_overrides=source_overrides,
        )

        _set_stage(GraphBuildStatus.VALIDATING_GRAPH, 75)
        # Consistency validation: verify MultiDiGraph node/edge integrity
        if built.graph.number_of_nodes() != len(built.nodes):
            raise RuntimeError("Graph node count validation mismatch.")
        for e in built.edges.values():
            if e.source_node_id not in built.nodes or e.target_node_id not in built.nodes:
                raise RuntimeError("Graph edge references missing endpoint node.")
            if not (0.0 <= e.confidence <= 1.0):
                raise RuntimeError("Graph edge confidence out of [0.0, 1.0] bounds.")

        _set_stage(GraphBuildStatus.PERSISTING_GRAPH, 85)
        node_count, edge_count = persist_built_graph_version(
            db, version=staging_version, built=built
        )

        duration_ms = int((time.perf_counter() - t_start) * 1000.0)
        stats = compute_graph_statistics(
            built,
            build_duration_ms=duration_ms,
            graph_version=version_key,
        )
        staging_version.node_count = node_count
        staging_version.edge_count = edge_count
        staging_version.unresolved_edge_count = built.unresolved_count
        staging_version.build_duration_ms = duration_ms
        staging_version.statistics = stats.model_dump(mode="json")
        db.commit()

        _set_stage(GraphBuildStatus.PUBLISHING_VERSION, 95)
        atomically_publish_graph_version(db, version=staging_version)
        cache_graph_statistics(repo.id, stats)

        now_done = _utcnow()
        job.status = GraphBuildStatus.COMPLETED.value
        job.current_stage = GraphBuildStatus.COMPLETED.value
        job.progress_pct = 100
        job.completed_at = now_done
        db.commit()
        db.refresh(job)
        return job

    except _GraphBuildCancelled:
        db.rollback()
        if staging_version is not None:
            sv = db.get(GraphIndexVersion, staging_version.id)
            if sv is not None:
                sv.is_active = False
                sv.build_status = GraphVersionStatus.FAILED.value
        fresh_job = db.get(GraphBuildJob, job_id)
        if fresh_job is not None:
            fresh_job.status = GraphBuildStatus.CANCELLED.value
            fresh_job.current_stage = GraphBuildStatus.CANCELLED.value
            fresh_job.cancelled_at = fresh_job.cancelled_at or _utcnow()
            fresh_job.completed_at = _utcnow()
            db.commit()
            db.refresh(fresh_job)
            return fresh_job
        return job

    except TransientIngestionError:
        db.rollback()
        if staging_version is not None:
            sv = db.get(GraphIndexVersion, staging_version.id)
            if sv is not None:
                sv.is_active = False
                sv.build_status = GraphVersionStatus.FAILED.value
                db.commit()
        raise

    except Exception as exc:
        logger.warning("Architecture graph build failed: %s", exc.__class__.__name__)
        db.rollback()
        if staging_version is not None:
            sv = db.get(GraphIndexVersion, staging_version.id)
            if sv is not None:
                sv.is_active = False
                sv.build_status = GraphVersionStatus.FAILED.value
        fresh_job = db.get(GraphBuildJob, job_id)
        if fresh_job is not None:
            fresh_job.status = GraphBuildStatus.FAILED.value
            fresh_job.current_stage = GraphBuildStatus.FAILED.value
            fresh_job.error_code = "GRAPH_BUILD_FAILED"
            fresh_job.error_message = redact_secrets_in_text(
                f"Graph build failed: {exc.__class__.__name__}"
            )[:300]
            fresh_job.completed_at = _utcnow()
            db.commit()
            db.refresh(fresh_job)
            return fresh_job
        raise


class _GraphBuildCancelled(Exception):
    pass


# --- Read / Query Service Functions for All 8 Graph REST Endpoints ---


def get_graph_overview(
    db: Session, *, repository_id: UUID, user_id: UUID
) -> GraphOverviewResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    files = _load_non_excluded_files(db, repo.id)
    current_rev = compute_repository_source_revision(repo, files) if files else repo.commit_sha
    active_version, is_stale, stale_reason = (
        get_compatible_published_graph_version(
            db, repository=repo, current_source_revision=current_rev
        )
        if current_rev
        else (
            get_active_graph_version(
                db, repository_id=repo.id, workspace_id=repo.workspace_id
            ),
            False,
            None,
        )
    )
    latest_job = _get_latest_graph_build_job(db, repo.id)

    if active_version is not None:
        cached = get_cached_graph_statistics(repo.id)
        if cached and cached.graph_version == active_version.version_key:
            stats = cached
        else:
            stats = GraphStatistics.model_validate(active_version.statistics or {})
            stats.graph_version = active_version.version_key
            stats.build_duration_ms = active_version.build_duration_ms
            cache_graph_statistics(repo.id, stats)
    else:
        stats = GraphStatistics()

    build_status: GraphBuildStatus | str = (
        GraphBuildStatus(latest_job.status)
        if latest_job is not None
        else ("COMPLETED" if active_version is not None else "NOT_BUILT")
    )
    if isinstance(build_status, str) and build_status != "NOT_BUILT":
        build_status = GraphBuildStatus(build_status)

    return GraphOverviewResponse(
        repository_id=repo.id,
        repository_name=repo.name,
        branch=repo.branch,
        current_source_revision=current_rev,
        graph_available=active_version is not None,
        is_stale=is_stale,
        stale_reason=stale_reason,
        active_version=to_version_schema(active_version) if active_version else None,
        latest_build_job=to_build_job_schema(latest_job) if latest_job else None,
        build_status=build_status,  # type: ignore[arg-type]
        node_count=active_version.node_count if active_version else 0,
        edge_count=active_version.edge_count if active_version else 0,
        statistics=stats,
        last_updated_at=active_version.published_at if active_version else None,
    )


def _require_active_version(db: Session, repo: Repository) -> GraphIndexVersion:
    version = get_active_graph_version(
        db, repository_id=repo.id, workspace_id=repo.workspace_id
    )
    if version is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="GRAPH_NOT_AVAILABLE",
            message="No published architecture graph exists for this repository yet.",
        )
    return version


def list_graph_nodes(
    db: Session,
    *,
    repository_id: UUID,
    user_id: UUID,
    query: str | None = None,
    node_types: Sequence[GraphNodeType] | None = None,
    languages: Sequence[str] | None = None,
    file_path: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> GraphNodeListResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    version = get_active_graph_version(
        db, repository_id=repo.id, workspace_id=repo.workspace_id
    )
    if version is None:
        return GraphNodeListResponse(
            repository_id=repo.id,
            graph_version=None,
            total=0,
            limit=limit,
            offset=offset,
            has_more=False,
            items=[],
        )

    rows, total = query_graph_nodes(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        query=query,
        node_types=node_types,
        languages=languages,
        file_path=file_path,
        limit=limit,
        offset=offset,
    )
    return GraphNodeListResponse(
        repository_id=repo.id,
        graph_version=version.version_key,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(rows)) < total,
        items=[to_node_schema(r) for r in rows],
    )


def get_graph_node_detail(
    db: Session,
    *,
    repository_id: UUID,
    user_id: UUID,
    node_id: str,
) -> GraphNodeDetailResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    version = _require_active_version(db, repo)
    node = get_graph_node_by_id(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        node_id=node_id,
    )
    if node is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="GRAPH_NODE_NOT_FOUND",
            message="Graph node not found in the active repository graph.",
        )

    incoming, incoming_total = query_graph_edges(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        target_node_id=node.node_id,
        limit=100,
    )
    outgoing, outgoing_total = query_graph_edges(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        source_node_id=node.node_id,
        limit=100,
    )

    related_ids = sorted(
        {
            *(e.source_node_id for e in incoming),
            *(e.target_node_id for e in outgoing),
        }
        - {node.node_id}
    )
    related_map = get_graph_nodes_by_ids(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        node_ids=related_ids,
    )
    return GraphNodeDetailResponse(
        node=to_node_schema(node),
        graph_version=version.version_key,
        incoming_count=incoming_total,
        outgoing_count=outgoing_total,
        incoming_edges=[to_edge_schema(e) for e in incoming],
        outgoing_edges=[to_edge_schema(e) for e in outgoing],
        related_nodes=[
            to_node_schema(related_map[rid]) for rid in related_ids if rid in related_map
        ],
    )


def get_graph_node_neighbors(
    db: Session,
    *,
    repository_id: UUID,
    user_id: UUID,
    node_id: str,
    direction: GraphTraversalDirection = "both",
    relation_types: Sequence[GraphRelationshipType] | None = None,
    node_types: Sequence[GraphNodeType] | None = None,
    max_depth: int = 1,
    max_nodes: int = 40,
    min_confidence: float = 0.0,
    settings: Settings | None = None,
) -> GraphNeighborResponse:
    cfg = settings or get_settings()
    if max_depth < 1 or max_depth > cfg.graph_max_allowed_depth:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_TRAVERSAL_DEPTH",
            message=f"max_depth must be between 1 and {cfg.graph_max_allowed_depth}.",
        )
    if max_nodes < 1 or max_nodes > cfg.graph_max_allowed_nodes:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_MAX_NODES",
            message=f"max_nodes must be between 1 and {cfg.graph_max_allowed_nodes}.",
        )

    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    version = _require_active_version(db, repo)
    center = get_graph_node_by_id(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        node_id=node_id,
    )
    if center is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="GRAPH_NODE_NOT_FOUND",
            message="Graph node not found in the active repository graph.",
        )

    result = traverse_neighborhood(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        seed_node_ids=[center.node_id],
        direction=direction,
        max_depth=max_depth,
        max_nodes=max_nodes,
        relation_types=relation_types,
        node_types=node_types,
        min_confidence=min_confidence,
    )
    ordered_nodes = sorted(
        result.nodes.values(),
        key=lambda n: (result.depth_by_node_id.get(n.node_id, 99), n.node_type, n.qualified_name),
    )
    return GraphNeighborResponse(
        repository_id=repo.id,
        graph_version=version.version_key,
        center_node=to_node_schema(center),
        direction=direction,
        max_depth=max_depth,
        max_nodes=max_nodes,
        truncated=result.truncated,
        nodes=[to_node_schema(n) for n in ordered_nodes],
        edges=[to_edge_schema(e) for e in result.edges],
        depth_by_node_id=result.depth_by_node_id,
    )


def list_graph_edges(
    db: Session,
    *,
    repository_id: UUID,
    user_id: UUID,
    source_node_id: str | None = None,
    target_node_id: str | None = None,
    relation_types: Sequence[GraphRelationshipType] | None = None,
    min_confidence: float = 0.0,
    limit: int = 100,
    offset: int = 0,
) -> GraphEdgeListResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    version = get_active_graph_version(
        db, repository_id=repo.id, workspace_id=repo.workspace_id
    )
    if version is None:
        return GraphEdgeListResponse(
            repository_id=repo.id,
            graph_version=None,
            total=0,
            limit=limit,
            offset=offset,
            has_more=False,
            items=[],
        )

    rows, total = query_graph_edges(
        db,
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        graph_version_id=version.id,
        source_node_id=source_node_id,
        target_node_id=target_node_id,
        relation_types=relation_types,
        min_confidence=min_confidence,
        limit=limit,
        offset=offset,
    )
    return GraphEdgeListResponse(
        repository_id=repo.id,
        graph_version=version.version_key,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(rows)) < total,
        items=[to_edge_schema(r) for r in rows],
    )


def get_graph_statistics(
    db: Session, *, repository_id: UUID, user_id: UUID
) -> GraphStatistics:
    overview = get_graph_overview(db, repository_id=repository_id, user_id=user_id)
    return overview.statistics


def expand_repository_graph(
    db: Session,
    *,
    repository_id: UUID,
    user_id: UUID,
    payload: GraphExpansionRequest,
    settings: Settings | None = None,
) -> GraphExpansionResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    return execute_graph_expansion_api(
        db, repository=repo, payload=payload, settings=settings
    )
