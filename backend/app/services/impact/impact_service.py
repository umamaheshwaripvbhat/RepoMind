"""Workspace-isolated Stage 7 Change-Impact Analysis orchestration and persistence service."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

import redis
from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import APIError
from app.core.secret_scanner import redact_secrets_in_text
from app.models.graph import (
    GraphEdge,
    GraphIndexVersion,
    GraphNode,
    GraphNodeType,
    GraphRelationshipType,
    GraphResolutionMethod,
    GraphVersionStatus,
)
from app.models.impact import (
    TERMINAL_IMPACT_ANALYSIS_STATES,
    ChangeImpactAnalysis,
    ChangeImpactApiEndpoint,
    ChangeImpactItem,
    ChangeImpactTestRecommendation,
    ChangeSourceType,
    ImpactAnalysisStatus,
    ImpactLevel,
    ImpactType,
    PublicInterfaceChangeType,
    TestRecommendationType,
)
from app.models.repository import Repository, RepositoryFile
from app.models.user import User
from app.models.workspace import WorkspaceRole
from app.schemas.impact import (
    ChangeImpactApiEndpointSchema,
    ChangeImpactItemSchema,
    ChangeImpactTestRecommendationSchema,
    ImpactAnalysisApisResponse,
    ImpactAnalysisDetailResponse,
    ImpactAnalysisItemsResponse,
    ImpactAnalysisListResponse,
    ImpactAnalysisProgressEvent,
    ImpactAnalysisRequest,
    ImpactAnalysisResponse,
    ImpactAnalysisTestsResponse,
    ImpactEvidence,
    ImpactGraphEdgeView,
    ImpactGraphNodeView,
    RelationshipHop,
)
from app.services.graph.graph_versioning import (
    compute_repository_source_revision,
    get_compatible_published_graph_version,
)
from app.services.impact.api_discovery import discover_affected_apis
from app.services.impact.change_detector import build_normalized_change_set
from app.services.impact.impact_explanations import (
    build_deterministic_summary,
    build_item_explanation,
    generate_optional_ai_explanation,
)
from app.services.impact.impact_scoring import score_impacted_node
from app.services.impact.impact_traversal import propagate_reverse_impact
from app.services.impact.symbol_resolver import resolve_change_set_seeds
from app.services.impact.test_discovery import discover_regression_tests, is_test_file_path
from app.services.repository_service import get_repository_for_user

logger = logging.getLogger(__name__)

IMPACT_STREAM_TTL_SECONDS = 3600


def _utcnow() -> datetime:
    return datetime.now(UTC)


def get_redis_client() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=1.5,
    )


def _impact_stream_key(analysis_id: UUID) -> str:
    return f"repomind:impact:events:{analysis_id}"


def _impact_seq_key(analysis_id: UUID) -> str:
    return f"repomind:impact:seq:{analysis_id}"


def publish_impact_event(
    *,
    analysis_id: UUID,
    repository_id: UUID,
    status_val: ImpactAnalysisStatus,
    stage: str,
    progress_pct: int,
    message: str,
    error_message: str | None = None,
) -> ImpactAnalysisProgressEvent:
    """Publish an ordered, replayable Stage 7 progress event to Redis Streams."""
    now = _utcnow()
    seq = 1
    event_id = f"local-{int(now.timestamp() * 1000)}"
    try:
        r = get_redis_client()
        seq = int(r.incr(_impact_seq_key(analysis_id)))
        r.expire(_impact_seq_key(analysis_id), IMPACT_STREAM_TTL_SECONDS)
        payload = {
            "sequence": seq,
            "analysis_id": str(analysis_id),
            "repository_id": str(repository_id),
            "status": status_val.value,
            "stage": stage,
            "progress_pct": progress_pct,
            "message": message,
            "error_message": error_message,
            "timestamp": now.isoformat().replace("+00:00", "Z"),
        }
        stream_id = r.xadd(
            _impact_stream_key(analysis_id),
            {"payload": json.dumps(payload)},
            maxlen=200,
            approximate=True,
        )
        r.expire(_impact_stream_key(analysis_id), IMPACT_STREAM_TTL_SECONDS)
        event_id = str(stream_id)
    except Exception as exc:
        logger.debug("Impact SSE publish skipped (Redis unavailable): %s", exc.__class__.__name__)

    return ImpactAnalysisProgressEvent(
        event_id=event_id,
        sequence=seq,
        analysis_id=analysis_id,
        repository_id=repository_id,
        status=status_val,
        stage=stage,
        progress_pct=progress_pct,
        message=message,
        error_message=error_message,
        timestamp=now,
    )


def read_impact_events(
    analysis_id: UUID, *, last_event_id: str | None = None
) -> list[ImpactAnalysisProgressEvent]:
    """Read retained progress events for SSE replay."""
    try:
        r = get_redis_client()
        start = f"({last_event_id}" if last_event_id else "-"
        entries = r.xrange(_impact_stream_key(analysis_id), min=start, max="+", count=200)
    except Exception:
        return []

    events: list[ImpactAnalysisProgressEvent] = []
    for stream_id, fields in entries:
        raw = fields.get("payload")
        if not raw:
            continue
        try:
            data = json.loads(raw)
            events.append(
                ImpactAnalysisProgressEvent(
                    event_id=str(stream_id),
                    sequence=int(data.get("sequence", 1)),
                    analysis_id=UUID(data["analysis_id"]),
                    repository_id=UUID(data["repository_id"]),
                    status=ImpactAnalysisStatus(data["status"]),
                    stage=str(data.get("stage", data["status"])),
                    progress_pct=int(data.get("progress_pct", 0)),
                    message=str(data.get("message", "")),
                    error_message=data.get("error_message"),
                    timestamp=datetime.fromisoformat(
                        str(data["timestamp"]).replace("Z", "+00:00")
                    ),
                )
            )
        except Exception:
            continue
    return events


def _dispatch_impact_task(analysis_id: UUID) -> str | None:
    from app.workers.tasks import run_change_impact_analysis_task

    try:
        res = run_change_impact_analysis_task.apply_async(
            args=[str(analysis_id)], queue="indexing"
        )
        return str(res.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Stage 7 Celery task: %s", exc.__class__.__name__)
        return None


def _compute_idempotency_key(
    repository_id: UUID, request: ImpactAnalysisRequest
) -> str:
    if request.idempotency_key:
        return request.idempotency_key.strip()[:128]
    canonical = json.dumps(
        {
            "repo": str(repository_id),
            "source_type": request.source_type.value,
            "base": request.base_revision,
            "target": request.target_revision,
            "manual": [m.model_dump(mode="json") for m in request.manual_changes],
            "diff_hash": (
                hashlib.sha256(request.unified_diff.encode("utf-8")).hexdigest()
                if request.unified_diff
                else None
            ),
            "config": request.config.model_dump(mode="json"),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:64]


def to_analysis_response(row: ChangeImpactAnalysis) -> ImpactAnalysisResponse:
    return ImpactAnalysisResponse(
        id=row.id,
        repository_id=row.repository_id,
        workspace_id=row.workspace_id,
        created_by=row.created_by,
        status=ImpactAnalysisStatus(row.status),
        current_stage=row.current_stage,
        progress_pct=row.progress_pct,
        analysis_type=ChangeSourceType(row.analysis_type),
        base_revision=row.base_revision,
        target_revision=row.target_revision,
        base_graph_version_id=row.base_graph_version_id,
        target_graph_version_id=row.target_graph_version_id,
        total_changed_files=row.total_changed_files,
        total_changed_symbols=row.total_changed_symbols,
        total_affected_nodes=row.total_affected_nodes,
        total_affected_files=row.total_affected_files,
        total_affected_modules=row.total_affected_modules,
        direct_impact_count=row.direct_impact_count,
        indirect_impact_count=row.indirect_impact_count,
        critical_impact_count=row.critical_impact_count,
        high_impact_count=row.high_impact_count,
        medium_impact_count=row.medium_impact_count,
        low_impact_count=row.low_impact_count,
        unresolved_count=row.unresolved_count,
        test_recommendations_count=row.test_recommendations_count,
        api_endpoints_count=row.api_endpoints_count,
        nodes_visited=row.nodes_visited,
        edges_traversed=row.edges_traversed,
        analysis_duration_ms=row.analysis_duration_ms,
        summary=row.summary,
        warnings=list(row.warnings or []),
        error_code=row.error_code,
        error_message=row.error_message,
        events_url=f"/api/v1/repos/{row.repository_id}/impact-analyses/{row.id}/events",
        started_at=row.started_at,
        completed_at=row.completed_at,
        cancelled_at=row.cancelled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_item_schema(row: ChangeImpactItem) -> ChangeImpactItemSchema:
    return ChangeImpactItemSchema(
        id=row.id,
        analysis_id=row.analysis_id,
        affected_node_id=row.affected_node_id,
        affected_file_id=row.affected_file_id,
        entity_name=row.entity_name,
        qualified_name=row.qualified_name,
        node_type=GraphNodeType(row.node_type),
        file_path=row.file_path,
        language=row.language,
        start_line=row.start_line,
        end_line=row.end_line,
        impact_level=ImpactLevel(row.impact_level),
        impact_type=ImpactType(row.impact_type),
        impact_score=row.impact_score,
        confidence=row.confidence,
        traversal_depth=row.traversal_depth,
        primary_relationship_type=(
            GraphRelationshipType(row.primary_relationship_type)
            if row.primary_relationship_type
            else None
        ),
        relationship_path=[
            RelationshipHop.model_validate(h) for h in (row.relationship_path or [])
        ],
        alternate_paths=[
            [RelationshipHop.model_validate(h) for h in path]
            for path in (row.alternate_paths or [])
        ],
        evidence=ImpactEvidence.model_validate(row.evidence or {}),
        explanation=row.explanation,
        created_at=row.created_at,
    )


def to_test_schema(
    row: ChangeImpactTestRecommendation,
) -> ChangeImpactTestRecommendationSchema:
    return ChangeImpactTestRecommendationSchema(
        id=row.id,
        analysis_id=row.analysis_id,
        test_file_id=row.test_file_id,
        test_file_path=row.test_file_path,
        test_name=row.test_name,
        recommendation_type=TestRecommendationType(row.recommendation_type),
        confidence=row.confidence,
        evidence=ImpactEvidence.model_validate(row.evidence or {}),
        reason=row.reason,
        created_at=row.created_at,
    )


def to_api_schema(row: ChangeImpactApiEndpoint) -> ChangeImpactApiEndpointSchema:
    return ChangeImpactApiEndpointSchema(
        id=row.id,
        analysis_id=row.analysis_id,
        affected_node_id=row.affected_node_id,
        http_method=row.http_method,
        route_path=row.route_path,
        interface_change_type=PublicInterfaceChangeType(row.interface_change_type),
        source_file_id=row.source_file_id,
        source_file_path=row.source_file_path,
        start_line=row.start_line,
        end_line=row.end_line,
        related_symbol=row.related_symbol,
        confidence=row.confidence,
        relationship_path=[
            RelationshipHop.model_validate(h) for h in (row.relationship_path or [])
        ],
        evidence=ImpactEvidence.model_validate(row.evidence or {}),
        created_at=row.created_at,
    )


def create_impact_analysis(
    db: Session,
    *,
    repository_id: UUID,
    user: User,
    request: ImpactAnalysisRequest,
    dispatch_task: Callable[[UUID], str | None] | None = None,
) -> ImpactAnalysisResponse:
    """Validate permissions, enforce idempotency, create queued analysis, and dispatch Celery."""
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )

    idem_key = _compute_idempotency_key(repo.id, request)
    # Prevent duplicate active analyses for the exact same idempotency key
    existing_active = db.scalar(
        select(ChangeImpactAnalysis).where(
            ChangeImpactAnalysis.repository_id == repo.id,
            ChangeImpactAnalysis.workspace_id == repo.workspace_id,
            ChangeImpactAnalysis.idempotency_key == idem_key,
            ChangeImpactAnalysis.status.notin_(
                [st.value for st in TERMINAL_IMPACT_ANALYSIS_STATES]
            ),
        )
    )
    if existing_active is not None:
        return to_analysis_response(existing_active)

    # Validate change set inputs early for fast 422 feedback on malformed diffs/revs
    # (the worker will re-load and execute the full analysis asynchronously)
    if request.source_type == ChangeSourceType.UNIFIED_DIFF and request.unified_diff:
        from app.services.impact.change_detector import parse_unified_diff

        parse_unified_diff(request.unified_diff)

    row = ChangeImpactAnalysis(
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        created_by=user.id,
        idempotency_key=idem_key,
        status=ImpactAnalysisStatus.QUEUED.value,
        current_stage=ImpactAnalysisStatus.QUEUED.value,
        progress_pct=0,
        analysis_type=request.source_type.value,
        base_revision=request.base_revision,
        target_revision=request.target_revision or repo.commit_sha,
        config_json=request.model_dump(mode="json"),
        warnings=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    publish_impact_event(
        analysis_id=row.id,
        repository_id=repo.id,
        status_val=ImpactAnalysisStatus.QUEUED,
        stage=ImpactAnalysisStatus.QUEUED.value,
        progress_pct=0,
        message="Change-impact analysis queued.",
    )

    dispatcher = dispatch_task or _dispatch_impact_task
    task_id = dispatcher(row.id)
    if task_id:
        row.celery_task_id = task_id
        db.commit()
        db.refresh(row)

    return to_analysis_response(row)


class _ImpactCancelled(Exception):
    pass


def _select_graph_versions(
    db: Session,
    *,
    repository: Repository,
    base_revision: str | None,
    target_revision: str | None,
) -> tuple[GraphIndexVersion | None, GraphIndexVersion | None, list[str]]:
    """Select compatible target and optional base published Stage 6 graph versions."""
    warnings: list[str] = []
    files = list(
        db.scalars(
            select(RepositoryFile).where(
                RepositoryFile.repository_id == repository.id,
                RepositoryFile.is_excluded.is_(False),
            )
        ).all()
    )
    current_rev = compute_repository_source_revision(repository, files)
    active_ver, is_stale, stale_reason = get_compatible_published_graph_version(
        db, repository=repository, current_source_revision=current_rev
    )

    target_ver: GraphIndexVersion | None = None
    if target_revision:
        target_ver = db.scalar(
            select(GraphIndexVersion)
            .where(
                GraphIndexVersion.repository_id == repository.id,
                GraphIndexVersion.workspace_id == repository.workspace_id,
                GraphIndexVersion.source_revision == target_revision,
                GraphIndexVersion.build_status == GraphVersionStatus.PUBLISHED.value,
            )
            .order_by(GraphIndexVersion.published_at.desc())
            .limit(1)
        )

    if target_ver is None and active_ver is not None:
        if is_stale and stale_reason:
            warnings.append(
                f"Active graph version {active_ver.version_key} may be stale: {stale_reason}. "
                "Rebuild the architecture graph for exact revision alignment."
            )
        if target_revision and active_ver.source_revision != target_revision:
            warnings.append(
                f"No graph version matches target revision '{target_revision}'; using active "
                f"graph '{active_ver.version_key}' (rev '{active_ver.source_revision}')."
            )
        target_ver = active_ver

    base_ver: GraphIndexVersion | None = None
    if base_revision:
        base_ver = db.scalar(
            select(GraphIndexVersion)
            .where(
                GraphIndexVersion.repository_id == repository.id,
                GraphIndexVersion.workspace_id == repository.workspace_id,
                GraphIndexVersion.source_revision == base_revision,
                GraphIndexVersion.build_status == GraphVersionStatus.PUBLISHED.value,
            )
            .order_by(GraphIndexVersion.published_at.desc())
            .limit(1)
        )
        if base_ver is None:
            warnings.append(
                f"No published base graph version found for revision '{base_revision}'; "
                "deleted-symbol and historical edge diffing are limited."
            )

    return base_ver, target_ver, warnings


def execute_impact_analysis_job(db: Session, *, analysis_id: UUID) -> ChangeImpactAnalysis:
    """Execute the complete deterministic Stage 7 Change-Impact Analysis pipeline."""
    row = db.get(ChangeImpactAnalysis, analysis_id)
    if row is None:
        raise ValueError(f"Impact analysis {analysis_id} not found.")

    if ImpactAnalysisStatus(row.status) in TERMINAL_IMPACT_ANALYSIS_STATES:
        return row

    repo = db.get(Repository, row.repository_id)
    if repo is None:
        row.status = ImpactAnalysisStatus.FAILED.value
        row.current_stage = ImpactAnalysisStatus.FAILED.value
        row.error_code = "REPOSITORY_NOT_FOUND"
        row.error_message = "Associated repository no longer exists."
        row.completed_at = _utcnow()
        db.commit()
        return row

    t_total = time.perf_counter()
    timings: dict[str, int] = {}
    warnings: list[str] = []

    def _advance(st: ImpactAnalysisStatus, pct: int, msg: str) -> None:
        db.refresh(row)
        if row.cancelled_at is not None or row.status == ImpactAnalysisStatus.CANCELLED.value:
            raise _ImpactCancelled()
        row.status = st.value
        row.current_stage = st.value
        row.progress_pct = pct
        db.commit()
        publish_impact_event(
            analysis_id=row.id,
            repository_id=repo.id,
            status_val=st,
            stage=st.value,
            progress_pct=pct,
            message=msg,
        )

    try:
        row.started_at = row.started_at or _utcnow()
        request = ImpactAnalysisRequest.model_validate(row.config_json or {})

        # 1. Change detection & normalization
        _advance(
            ImpactAnalysisStatus.LOADING_CHANGE_SET,
            10,
            "Detecting and normalizing change set...",
        )
        # Strictly test-only deterministic failure injection (impossible in dev/prod)
        if (
            get_settings().app_env == "test"
            and os.getenv("APP_ENV", "").strip().lower() == "test"
        ):
            fail_sentinel = os.getenv("REPOMIND_TEST_FAIL_IMPACT_SENTINEL", "").strip()
            if fail_sentinel and os.path.exists(fail_sentinel):
                raise RuntimeError("Injected test-only impact analysis failure")
        t0 = time.perf_counter()
        change_set, cs_warnings = build_normalized_change_set(
            db, repository=repo, request=request, created_by=row.created_by
        )
        timings["change_detection_ms"] = int((time.perf_counter() - t0) * 1000)
        warnings.extend(cs_warnings)

        # 2. Load compatible Stage 6 graph versions
        _advance(
            ImpactAnalysisStatus.LOADING_GRAPH_VERSIONS,
            22,
            "Validating compatible Stage 6 architecture graph versions...",
        )
        base_ver, target_ver, gv_warnings = _select_graph_versions(
            db,
            repository=repo,
            base_revision=change_set.base_revision,
            target_revision=change_set.target_revision,
        )
        warnings.extend(gv_warnings)

        if target_ver is None:
            raise APIError(
                status_code=status.HTTP_409_CONFLICT,
                code="ARCHITECTURE_GRAPH_UNAVAILABLE",
                message=(
                    "No published Stage 6 architecture graph exists for this repository. "
                    "Build the architecture graph before running Change-Impact Analysis."
                ),
            )

        row.base_graph_version_id = base_ver.id if base_ver else None
        row.target_graph_version_id = target_ver.id
        db.commit()

        # 3. Resolve changed files & symbols to graph seeds
        _advance(
            ImpactAnalysisStatus.RESOLVING_CHANGED_SYMBOLS,
            35,
            "Resolving changed files and symbols against architecture graph...",
        )
        t0 = time.perf_counter()
        seed_res = resolve_change_set_seeds(
            db,
            change_set=change_set,
            target_graph_version_id=target_ver.id,
            base_graph_version_id=base_ver.id if base_ver else None,
        )
        timings["symbol_resolution_ms"] = int((time.perf_counter() - t0) * 1000)
        warnings.extend(seed_res.warnings)

        _advance(
            ImpactAnalysisStatus.BUILDING_SEED_SET,
            45,
            f"Resolved {len(seed_res.seeds)} seed node(s) ({len(seed_res.unresolved)} unresolved).",
        )

        # 4. Bounded reverse-dependency traversal
        _advance(
            ImpactAnalysisStatus.TRAVERSING_DEPENDENCIES,
            58,
            "Propagating reverse dependencies through architecture graph...",
        )
        t0 = time.perf_counter()
        target_seed_ids = [
            s.node.node_id for s in seed_res.seeds if s.graph_version_id == target_ver.id
        ]
        traversal = propagate_reverse_impact(
            db,
            repository_id=repo.id,
            workspace_id=repo.workspace_id,
            graph_version_id=target_ver.id,
            seed_node_ids=target_seed_ids,
            max_depth=request.config.max_depth,
            max_nodes=request.config.max_nodes,
            max_edges=request.config.max_edges,
            min_confidence=request.config.min_confidence,
            allowed_relationship_types=request.config.allowed_relationship_types,
        )
        timings["graph_traversal_ms"] = int((time.perf_counter() - t0) * 1000)
        warnings.extend(traversal.warnings)

        # 5. Deterministic scoring & classification
        _advance(
            ImpactAnalysisStatus.CLASSIFYING_IMPACT,
            70,
            "Scoring and classifying affected components...",
        )
        scored_items: list[tuple[Any, Any, str]] = []
        for rec in traversal.impacted.values():
            scored = score_impacted_node(rec)
            explanation = build_item_explanation(rec, scored)
            scored_items.append((rec, scored, explanation))

        scored_items.sort(
            key=lambda pair: (-pair[1].impact_score, pair[0].depth, pair[0].node.qualified_name)
        )

        # 6. Regression test discovery
        _advance(
            ImpactAnalysisStatus.DISCOVERING_TESTS,
            78,
            "Discovering graph-linked regression test candidates...",
        )
        t0 = time.perf_counter()
        discovered_tests = discover_regression_tests(
            db,
            repository_id=repo.id,
            workspace_id=repo.workspace_id,
            graph_version_id=target_ver.id,
            graph_version_key=target_ver.version_key,
            traversal=traversal,
        )
        timings["test_discovery_ms"] = int((time.perf_counter() - t0) * 1000)
        if not discovered_tests:
            warnings.append("No directly associated test was identified.")

        # 7. API endpoint & public interface discovery
        _advance(
            ImpactAnalysisStatus.DISCOVERING_APIS,
            85,
            "Inspecting statically identifiable API endpoints and public interfaces...",
        )
        t0 = time.perf_counter()
        discovered_apis, api_note = discover_affected_apis(
            repository=repo,
            graph_version_key=target_ver.version_key,
            traversal=traversal,
        )
        timings["api_discovery_ms"] = int((time.perf_counter() - t0) * 1000)

        # 8. Build deterministic summary + optional grounded AI explanation
        _advance(
            ImpactAnalysisStatus.BUILDING_EXPLANATIONS,
            92,
            "Building evidence-backed explanations...",
        )
        affected_files = {
            rec.node.file_path for rec, _, _ in scored_items if rec.node.file_path
        }
        affected_modules = {
            str(PurePosixPath(fp).parent) for fp in affected_files if "/" in fp
        }
        direct_count = sum(1 for _, sc, _ in scored_items if sc.impact_type == ImpactType.DIRECT)
        indirect_count = sum(
            1 for _, sc, _ in scored_items if sc.impact_type == ImpactType.INDIRECT
        )
        critical_count = sum(
            1 for _, sc, _ in scored_items if sc.impact_level == ImpactLevel.CRITICAL
        )
        high_count = sum(1 for _, sc, _ in scored_items if sc.impact_level == ImpactLevel.HIGH)
        medium_count = sum(
            1 for _, sc, _ in scored_items if sc.impact_level == ImpactLevel.MEDIUM
        )
        low_count = sum(1 for _, sc, _ in scored_items if sc.impact_level == ImpactLevel.LOW)
        unresolved_count = len(seed_res.unresolved) + sum(
            1 for _, sc, _ in scored_items if sc.impact_level == ImpactLevel.UNRESOLVED
        )

        summary = build_deterministic_summary(
            repository_name=repo.name,
            changed_files=change_set.changed_file_count,
            changed_symbols=change_set.changed_symbol_count,
            affected_nodes=len(scored_items),
            direct_count=direct_count,
            indirect_count=indirect_count,
            critical_count=critical_count,
            high_count=high_count,
            test_count=len(discovered_tests),
            api_count=len(discovered_apis),
            unresolved_count=unresolved_count,
        )

        ai_explanation: str | None = None
        ai_meta: dict[str, Any] = {"status": "disabled"}
        if request.config.enable_ai_explanation:
            ai_explanation, ai_meta = generate_optional_ai_explanation(
                repository_name=repo.name,
                deterministic_summary=summary,
                top_items=scored_items,
                tests=discovered_tests,
                apis=discovered_apis,
                warnings=warnings,
                db=db,
                analysis_id=row.id,
                workspace_id=repo.workspace_id,
            )

        # 9. Persist results atomically
        _advance(
            ImpactAnalysisStatus.PERSISTING_RESULTS,
            96,
            "Persisting change-impact report to PostgreSQL...",
        )
        # Clear any partial rows from a prior retry
        db.execute(delete(ChangeImpactItem).where(ChangeImpactItem.analysis_id == row.id))
        db.execute(
            delete(ChangeImpactTestRecommendation).where(
                ChangeImpactTestRecommendation.analysis_id == row.id
            )
        )
        db.execute(
            delete(ChangeImpactApiEndpoint).where(
                ChangeImpactApiEndpoint.analysis_id == row.id
            )
        )

        for rec, scored, explanation in scored_items:
            evidence_dict = ImpactEvidence(
                graph_version=target_ver.version_key,
                seed_node_id=rec.seed_node_id,
                seed_qualified_name=rec.seed_qualified_name,
                source_file_path=rec.node.file_path,
                source_line=rec.node.start_line,
                resolution_methods=sorted({h.resolution_method for h in rec.shortest_path}),
                path_count=scored.path_count,
                is_public_interface=scored.is_public_interface,
            ).model_dump(mode="json")

            db.add(
                ChangeImpactItem(
                    analysis_id=row.id,
                    repository_id=repo.id,
                    workspace_id=repo.workspace_id,
                    affected_node_id=rec.node.node_id,
                    affected_file_id=rec.node.file_id,
                    entity_name=rec.node.name,
                    qualified_name=rec.node.qualified_name,
                    node_type=rec.node.node_type,
                    file_path=rec.node.file_path,
                    language=rec.node.language,
                    start_line=rec.node.start_line,
                    end_line=rec.node.end_line,
                    impact_level=scored.impact_level.value,
                    impact_type=scored.impact_type.value,
                    impact_score=scored.impact_score,
                    confidence=scored.confidence,
                    traversal_depth=rec.depth,
                    primary_relationship_type=rec.primary_relation_type,
                    relationship_path=[h.model_dump(mode="json") for h in rec.shortest_path],
                    alternate_paths=[
                        [h.model_dump(mode="json") for h in alt] for alt in rec.alternate_paths
                    ],
                    evidence=evidence_dict,
                    explanation=explanation,
                )
            )

        # Persist unresolved change items explicitly
        for unres in seed_res.unresolved:
            unres_path = (
                unres.change_item.new_file_path
                or unres.change_item.old_file_path
                or "<unknown>"
            )
            unres_node_type = (
                unres.change_item.symbol_type.value
                if unres.change_item.symbol_type is not None
                and unres.change_item.symbol_type.value in {t.value for t in GraphNodeType}
                else GraphNodeType.FILE.value
            )
            db.add(
                ChangeImpactItem(
                    analysis_id=row.id,
                    repository_id=repo.id,
                    workspace_id=repo.workspace_id,
                    affected_node_id=f"unresolved:{unres.change_item.change_id}",
                    affected_file_id=unres.change_item.file_id,
                    entity_name=unres.change_item.qualified_symbol_name or unres_path,
                    qualified_name=unres.change_item.qualified_symbol_name or unres_path,
                    node_type=unres_node_type,
                    file_path=unres_path,
                    language=unres.change_item.language,
                    start_line=(
                        unres.change_item.new_start_line or unres.change_item.old_start_line
                    ),
                    end_line=unres.change_item.new_end_line or unres.change_item.old_end_line,
                    impact_level=ImpactLevel.UNRESOLVED.value,
                    impact_type=ImpactType.UNRESOLVED.value,
                    impact_score=0.0,
                    confidence=0.0,
                    traversal_depth=0,
                    primary_relationship_type=None,
                    relationship_path=[],
                    alternate_paths=[],
                    evidence=ImpactEvidence(
                        graph_version=target_ver.version_key,
                        source_file_path=unres_path,
                        source_line=(
                            unres.change_item.new_start_line or unres.change_item.old_start_line
                        ),
                    ).model_dump(mode="json"),
                    explanation=unres.reason,
                )
            )

        for t_cand in discovered_tests:
            db.add(
                ChangeImpactTestRecommendation(
                    analysis_id=row.id,
                    repository_id=repo.id,
                    workspace_id=repo.workspace_id,
                    test_file_id=t_cand.test_file_id,
                    test_file_path=t_cand.test_file_path,
                    test_name=t_cand.test_name,
                    recommendation_type=t_cand.recommendation_type.value,
                    confidence=t_cand.confidence,
                    evidence=t_cand.evidence,
                    reason=t_cand.reason,
                )
            )

        for api_ep in discovered_apis:
            db.add(
                ChangeImpactApiEndpoint(
                    analysis_id=row.id,
                    repository_id=repo.id,
                    workspace_id=repo.workspace_id,
                    affected_node_id=api_ep.affected_node_id,
                    http_method=api_ep.http_method,
                    route_path=api_ep.route_path,
                    interface_change_type=api_ep.interface_change_type.value,
                    source_file_id=api_ep.source_file_id,
                    source_file_path=api_ep.source_file_path,
                    start_line=api_ep.start_line,
                    end_line=api_ep.end_line,
                    related_symbol=api_ep.related_symbol,
                    confidence=api_ep.confidence,
                    relationship_path=[
                        h.model_dump(mode="json") for h in api_ep.relationship_path
                    ],
                    evidence=api_ep.evidence,
                )
            )

        total_ms = max(1, int((time.perf_counter() - t_total) * 1000))
        timings["total_ms"] = total_ms

        row.change_set_metadata = {
            **change_set.model_dump(mode="json"),
            "seed_node_ids": sorted(traversal.seed_nodes.keys()),
            "api_discovery_note": api_note,
        }
        row.total_changed_files = change_set.changed_file_count
        row.total_changed_symbols = change_set.changed_symbol_count
        row.total_affected_nodes = len(scored_items)
        row.total_affected_files = len(affected_files)
        row.total_affected_modules = len(affected_modules)
        row.direct_impact_count = direct_count
        row.indirect_impact_count = indirect_count
        row.critical_impact_count = critical_count
        row.high_impact_count = high_count
        row.medium_impact_count = medium_count
        row.low_impact_count = low_count
        row.unresolved_count = unresolved_count
        row.test_recommendations_count = len(discovered_tests)
        row.api_endpoints_count = len(discovered_apis)
        row.nodes_visited = traversal.nodes_visited
        row.edges_traversed = traversal.edges_traversed
        row.analysis_duration_ms = total_ms
        row.stage_timings_ms = timings
        row.summary = summary
        row.ai_explanation = ai_explanation
        row.ai_explanation_metadata = ai_meta
        row.warnings = list(dict.fromkeys(warnings))
        row.status = ImpactAnalysisStatus.COMPLETED.value
        row.current_stage = ImpactAnalysisStatus.COMPLETED.value
        row.progress_pct = 100
        row.completed_at = _utcnow()
        db.commit()
        db.refresh(row)

        publish_impact_event(
            analysis_id=row.id,
            repository_id=repo.id,
            status_val=ImpactAnalysisStatus.COMPLETED,
            stage=ImpactAnalysisStatus.COMPLETED.value,
            progress_pct=100,
            message="Change-impact analysis completed.",
        )
        return row

    except _ImpactCancelled:
        db.rollback()
        row = db.get(ChangeImpactAnalysis, analysis_id)
        if row is not None:
            now = _utcnow()
            row.status = ImpactAnalysisStatus.CANCELLED.value
            row.current_stage = ImpactAnalysisStatus.CANCELLED.value
            row.cancelled_at = row.cancelled_at or now
            row.completed_at = now
            db.commit()
            publish_impact_event(
                analysis_id=row.id,
                repository_id=row.repository_id,
                status_val=ImpactAnalysisStatus.CANCELLED,
                stage=ImpactAnalysisStatus.CANCELLED.value,
                progress_pct=row.progress_pct,
                message="Change-impact analysis cancelled.",
            )
            db.refresh(row)
            return row
        raise

    except Exception as exc:
        db.rollback()
        row = db.get(ChangeImpactAnalysis, analysis_id)
        if row is not None:
            safe_msg = redact_secrets_in_text(
                exc.message if isinstance(exc, APIError) else str(exc)
            )[:400]
            err_code = (
                exc.code if isinstance(exc, APIError) else exc.__class__.__name__.upper()[:60]
            )
            row.status = ImpactAnalysisStatus.FAILED.value
            row.current_stage = ImpactAnalysisStatus.FAILED.value
            row.error_code = err_code
            row.error_message = safe_msg
            row.completed_at = _utcnow()
            db.commit()
            publish_impact_event(
                analysis_id=row.id,
                repository_id=row.repository_id,
                status_val=ImpactAnalysisStatus.FAILED,
                stage=ImpactAnalysisStatus.FAILED.value,
                progress_pct=row.progress_pct,
                message="Change-impact analysis failed.",
                error_message=safe_msg,
            )
            db.refresh(row)
            return row
        raise


def list_impact_analyses(
    db: Session,
    *,
    repository_id: UUID,
    user: User,
    status_filter: ImpactAnalysisStatus | None = None,
    revision: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> ImpactAnalysisListResponse:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user.id, min_role=WorkspaceRole.VIEWER
    )
    bounded_limit = max(1, min(limit, 100))
    bounded_offset = max(0, offset)

    stmt = select(ChangeImpactAnalysis).where(
        ChangeImpactAnalysis.repository_id == repo.id,
        ChangeImpactAnalysis.workspace_id == repo.workspace_id,
    )
    if status_filter is not None:
        stmt = stmt.where(ChangeImpactAnalysis.status == status_filter.value)
    if revision:
        stmt = stmt.where(
            (ChangeImpactAnalysis.target_revision == revision)
            | (ChangeImpactAnalysis.base_revision == revision)
        )

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(ChangeImpactAnalysis.created_at.desc())
            .offset(bounded_offset)
            .limit(bounded_limit)
        ).all()
    )
    return ImpactAnalysisListResponse(
        repository_id=repo.id,
        total=total,
        limit=bounded_limit,
        offset=bounded_offset,
        has_more=(bounded_offset + len(rows)) < total,
        items=[to_analysis_response(r) for r in rows],
    )


def _get_analysis_for_user(
    db: Session,
    *,
    repository_id: UUID,
    analysis_id: UUID,
    user: User,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> tuple[Repository, ChangeImpactAnalysis]:
    repo = get_repository_for_user(
        db, repo_id=repository_id, user_id=user.id, min_role=min_role
    )
    row = db.scalar(
        select(ChangeImpactAnalysis).where(
            ChangeImpactAnalysis.id == analysis_id,
            ChangeImpactAnalysis.repository_id == repo.id,
            ChangeImpactAnalysis.workspace_id == repo.workspace_id,
        )
    )
    if row is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="IMPACT_ANALYSIS_NOT_FOUND",
            message="Change-impact analysis not found.",
        )
    return repo, row


def _build_impact_subgraph_views(
    db: Session,
    *,
    analysis: ChangeImpactAnalysis,
    items: list[ChangeImpactItem],
) -> tuple[list[ImpactGraphNodeView], list[ImpactGraphEdgeView]]:
    """Build bounded React Flow node & edge views for the Change-Impact dependency graph."""
    nodes_by_id: dict[str, ImpactGraphNodeView] = {}
    edges_by_id: dict[str, ImpactGraphEdgeView] = {}

    seed_ids = list((analysis.change_set_metadata or {}).get("seed_node_ids") or [])
    if seed_ids and analysis.target_graph_version_id is not None:
        seed_rows = list(
            db.scalars(
                select(GraphNode).where(
                    GraphNode.repository_id == analysis.repository_id,
                    GraphNode.workspace_id == analysis.workspace_id,
                    GraphNode.graph_version_id == analysis.target_graph_version_id,
                    GraphNode.node_id.in_(seed_ids),
                )
            ).all()
        )
        for sn in seed_rows:
            nodes_by_id[sn.node_id] = ImpactGraphNodeView(
                id=sn.node_id,
                name=sn.name,
                qualified_name=sn.qualified_name,
                node_type=GraphNodeType(sn.node_type),
                role="seed",
                impact_level=None,
                impact_score=None,
                confidence=1.0,
                depth=0,
                file_id=sn.file_id,
                file_path=sn.file_path,
                start_line=sn.start_line,
                end_line=sn.end_line,
            )

    for item in items[:60]:
        if item.affected_node_id in nodes_by_id:
            continue
        if item.impact_level == ImpactLevel.UNRESOLVED.value:
            role = "unresolved"
        elif is_test_file_path(item.file_path):
            role = "test"
        elif item.impact_type == ImpactType.DIRECT.value:
            role = "direct"
        else:
            role = "indirect"

        nodes_by_id[item.affected_node_id] = ImpactGraphNodeView(
            id=item.affected_node_id,
            name=item.entity_name,
            qualified_name=item.qualified_name,
            node_type=GraphNodeType(item.node_type),
            role=role,
            impact_level=ImpactLevel(item.impact_level),
            impact_score=item.impact_score,
            confidence=item.confidence,
            depth=item.traversal_depth,
            file_id=item.affected_file_id,
            file_path=item.file_path,
            start_line=item.start_line,
            end_line=item.end_line,
        )

        for hop_raw in item.relationship_path or []:
            src_id = str(hop_raw.get("source_node_id", ""))
            tgt_id = str(hop_raw.get("target_node_id", ""))
            rel = str(hop_raw.get("relation_type", ""))
            if not src_id or not tgt_id:
                continue
            eid = f"{src_id}:{rel}:{tgt_id}"
            if eid not in edges_by_id:
                edges_by_id[eid] = ImpactGraphEdgeView(
                    id=eid,
                    source_node_id=src_id,
                    target_node_id=tgt_id,
                    relation_type=GraphRelationshipType(rel),
                    confidence=float(hop_raw.get("confidence", 0.5)),
                    resolution_method=GraphResolutionMethod(
                        str(
                            hop_raw.get(
                                "resolution_method",
                                GraphResolutionMethod.INFERRED_AMBIGUOUS.value,
                            )
                        )
                    ),
                    source_file_path=hop_raw.get("source_file_path"),
                    source_line=hop_raw.get("source_line"),
                )

    # Filter edges to those whose both endpoints are in the visible subgraph
    visible_edges = [
        e
        for e in edges_by_id.values()
        if e.source_node_id in nodes_by_id and e.target_node_id in nodes_by_id
    ]
    return list(nodes_by_id.values()), visible_edges


def get_impact_analysis_detail(
    db: Session, *, repository_id: UUID, analysis_id: UUID, user: User
) -> ImpactAnalysisDetailResponse:
    repo, row = _get_analysis_for_user(
        db,
        repository_id=repository_id,
        analysis_id=analysis_id,
        user=user,
        min_role=WorkspaceRole.VIEWER,
    )
    target_ver_key: str | None = None
    base_ver_key: str | None = None
    if row.target_graph_version_id:
        tv = db.get(GraphIndexVersion, row.target_graph_version_id)
        target_ver_key = tv.version_key if tv else None
    if row.base_graph_version_id:
        bv = db.get(GraphIndexVersion, row.base_graph_version_id)
        base_ver_key = bv.version_key if bv else None

    top_items = list(
        db.scalars(
            select(ChangeImpactItem)
            .where(ChangeImpactItem.analysis_id == row.id)
            .order_by(ChangeImpactItem.impact_score.desc(), ChangeImpactItem.traversal_depth.asc())
            .limit(60)
        ).all()
    )
    g_nodes, g_edges = _build_impact_subgraph_views(db, analysis=row, items=top_items)

    base = to_analysis_response(row)
    return ImpactAnalysisDetailResponse(
        **base.model_dump(),
        repository_name=repo.name,
        target_graph_version_key=target_ver_key,
        base_graph_version_key=base_ver_key,
        change_set_metadata=dict(row.change_set_metadata or {}),
        stage_timings_ms=dict(row.stage_timings_ms or {}),
        ai_explanation=row.ai_explanation,
        ai_explanation_metadata=dict(row.ai_explanation_metadata or {}),
        graph_nodes=g_nodes,
        graph_edges=g_edges,
    )


def list_impact_items(
    db: Session,
    *,
    repository_id: UUID,
    analysis_id: UUID,
    user: User,
    impact_level: ImpactLevel | None = None,
    impact_type: ImpactType | None = None,
    node_type: str | None = None,
    file_path: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ImpactAnalysisItemsResponse:
    _, row = _get_analysis_for_user(
        db, repository_id=repository_id, analysis_id=analysis_id, user=user
    )
    bounded_limit = max(1, min(limit, 200))
    bounded_offset = max(0, offset)

    stmt = select(ChangeImpactItem).where(ChangeImpactItem.analysis_id == row.id)
    if impact_level is not None:
        stmt = stmt.where(ChangeImpactItem.impact_level == impact_level.value)
    if impact_type is not None:
        stmt = stmt.where(ChangeImpactItem.impact_type == impact_type.value)
    if node_type:
        stmt = stmt.where(ChangeImpactItem.node_type == node_type)
    if file_path:
        stmt = stmt.where(ChangeImpactItem.file_path.ilike(f"%{file_path.strip()}%"))
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            ChangeImpactItem.entity_name.ilike(pattern)
            | ChangeImpactItem.qualified_name.ilike(pattern)
            | ChangeImpactItem.file_path.ilike(pattern)
        )

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(
                ChangeImpactItem.impact_score.desc(),
                ChangeImpactItem.traversal_depth.asc(),
                ChangeImpactItem.qualified_name.asc(),
            )
            .offset(bounded_offset)
            .limit(bounded_limit)
        ).all()
    )
    return ImpactAnalysisItemsResponse(
        analysis_id=row.id,
        total=total,
        limit=bounded_limit,
        offset=bounded_offset,
        has_more=(bounded_offset + len(rows)) < total,
        items=[to_item_schema(r) for r in rows],
    )


def list_impact_tests(
    db: Session, *, repository_id: UUID, analysis_id: UUID, user: User
) -> ImpactAnalysisTestsResponse:
    _, row = _get_analysis_for_user(
        db, repository_id=repository_id, analysis_id=analysis_id, user=user
    )
    rows = list(
        db.scalars(
            select(ChangeImpactTestRecommendation)
            .where(ChangeImpactTestRecommendation.analysis_id == row.id)
            .order_by(
                ChangeImpactTestRecommendation.confidence.desc(),
                ChangeImpactTestRecommendation.test_file_path.asc(),
            )
        ).all()
    )
    msg = "No directly associated test was identified." if not rows else None
    return ImpactAnalysisTestsResponse(
        analysis_id=row.id,
        total=len(rows),
        message=msg,
        items=[to_test_schema(r) for r in rows],
    )


def list_impact_apis(
    db: Session, *, repository_id: UUID, analysis_id: UUID, user: User
) -> ImpactAnalysisApisResponse:
    _, row = _get_analysis_for_user(
        db, repository_id=repository_id, analysis_id=analysis_id, user=user
    )
    rows = list(
        db.scalars(
            select(ChangeImpactApiEndpoint)
            .where(ChangeImpactApiEndpoint.analysis_id == row.id)
            .order_by(
                ChangeImpactApiEndpoint.confidence.desc(),
                ChangeImpactApiEndpoint.source_file_path.asc(),
            )
        ).all()
    )
    note = (row.change_set_metadata or {}).get("api_discovery_note")
    return ImpactAnalysisApisResponse(
        analysis_id=row.id,
        total=len(rows),
        discovery_note=str(note) if note else None,
        items=[to_api_schema(r) for r in rows],
    )


def cancel_impact_analysis(
    db: Session, *, repository_id: UUID, analysis_id: UUID, user: User
) -> ImpactAnalysisResponse:
    _, row = _get_analysis_for_user(
        db,
        repository_id=repository_id,
        analysis_id=analysis_id,
        user=user,
        min_role=WorkspaceRole.MEMBER,
    )
    if ImpactAnalysisStatus(row.status) in TERMINAL_IMPACT_ANALYSIS_STATES:
        return to_analysis_response(row)

    now = _utcnow()
    row.cancelled_at = now
    row.status = ImpactAnalysisStatus.CANCELLED.value
    row.current_stage = ImpactAnalysisStatus.CANCELLED.value
    row.completed_at = now
    db.commit()
    db.refresh(row)

    publish_impact_event(
        analysis_id=row.id,
        repository_id=row.repository_id,
        status_val=ImpactAnalysisStatus.CANCELLED,
        stage=ImpactAnalysisStatus.CANCELLED.value,
        progress_pct=row.progress_pct,
        message="Change-impact analysis cancelled.",
    )
    return to_analysis_response(row)


def delete_impact_analysis(
    db: Session, *, repository_id: UUID, analysis_id: UUID, user: User
) -> None:
    _, row = _get_analysis_for_user(
        db,
        repository_id=repository_id,
        analysis_id=analysis_id,
        user=user,
        min_role=WorkspaceRole.ADMIN,
    )
    db.execute(delete(ChangeImpactApiEndpoint).where(ChangeImpactApiEndpoint.analysis_id == row.id))
    db.execute(
        delete(ChangeImpactTestRecommendation).where(
            ChangeImpactTestRecommendation.analysis_id == row.id
        )
    )
    db.execute(delete(ChangeImpactItem).where(ChangeImpactItem.analysis_id == row.id))
    db.delete(row)
    db.commit()


# Keep GraphEdge imported for typing completeness
_ = GraphEdge
