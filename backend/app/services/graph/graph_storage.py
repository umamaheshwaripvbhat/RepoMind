"""Batched PostgreSQL persistence and workspace-isolated queries for Stage 6 graph data."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.models.graph import (
    GraphBuildJob,
    GraphBuildStatus,
    GraphEdge,
    GraphIndexVersion,
    GraphNode,
    GraphNodeType,
    GraphRelationshipType,
    GraphResolutionMethod,
    GraphVersionStatus,
)
from app.schemas.graph import (
    GraphBuildJobSchema,
    GraphEdgeSchema,
    GraphNodeSchema,
    GraphVersionSchema,
)
from app.services.graph.graph_statistics import invalidate_graph_statistics_cache
from app.services.graph.graph_types import BuiltGraphResult

_BATCH_SIZE = 500


def to_node_schema(row: GraphNode) -> GraphNodeSchema:
    return GraphNodeSchema(
        id=row.node_id,
        repository_id=row.repository_id,
        workspace_id=row.workspace_id,
        graph_version_id=row.graph_version_id,
        file_id=row.file_id,
        symbol_id=row.symbol_id,
        node_type=GraphNodeType(row.node_type),
        name=row.name,
        qualified_name=row.qualified_name,
        file_path=row.file_path,
        language=row.language,
        start_line=row.start_line,
        end_line=row.end_line,
        start_column=row.start_column,
        end_column=row.end_column,
        commit_sha=row.commit_sha,
        parser_type=row.parser_type,
        metadata=dict(row.metadata_json or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_edge_schema(row: GraphEdge) -> GraphEdgeSchema:
    return GraphEdgeSchema(
        id=row.edge_id,
        source_node_id=row.source_node_id,
        target_node_id=row.target_node_id,
        relation_type=GraphRelationshipType(row.relation_type),
        repository_id=row.repository_id,
        graph_version_id=row.graph_version_id,
        confidence=float(row.confidence),
        resolution_method=GraphResolutionMethod(row.resolution_method),
        source_file_path=row.source_file_path,
        source_line=row.source_line,
        metadata=dict(row.metadata_json or {}),
        created_at=row.created_at,
    )


def to_version_schema(row: GraphIndexVersion) -> GraphVersionSchema:
    return GraphVersionSchema(
        id=row.id,
        version_key=row.version_key,
        repository_id=row.repository_id,
        source_revision=row.source_revision,
        chunk_index_version=row.chunk_index_version,
        node_count=row.node_count,
        edge_count=row.edge_count,
        unresolved_edge_count=row.unresolved_edge_count,
        graph_schema_version=row.graph_schema_version,
        build_status=GraphVersionStatus(row.build_status),
        is_active=row.is_active,
        build_duration_ms=row.build_duration_ms,
        created_at=row.created_at,
        published_at=row.published_at,
    )


def to_build_job_schema(row: GraphBuildJob) -> GraphBuildJobSchema:
    return GraphBuildJobSchema(
        id=row.id,
        repository_id=row.repository_id,
        graph_version_id=row.graph_version_id,
        source_revision=row.source_revision,
        status=GraphBuildStatus(row.status),
        progress_pct=row.progress_pct,
        current_stage=row.current_stage,
        error_code=row.error_code,
        error_message=row.error_message,
        retry_count=row.retry_count,
        started_at=row.started_at,
        completed_at=row.completed_at,
        cancelled_at=row.cancelled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def persist_built_graph_version(
    db: Session,
    *,
    version: GraphIndexVersion,
    built: BuiltGraphResult,
) -> tuple[int, int]:
    """Persist all built nodes and edges in batches under the staging GraphIndexVersion."""
    node_rows = [
        GraphNode(
            node_id=n.node_id,
            graph_version_id=version.id,
            repository_id=version.repository_id,
            workspace_id=version.workspace_id,
            file_id=n.file_id,
            symbol_id=n.symbol_id,
            node_type=n.node_type.value,
            name=n.name[:255],
            qualified_name=n.qualified_name[:512],
            file_path=n.file_path,
            language=n.language,
            start_line=n.start_line,
            end_line=n.end_line,
            start_column=n.start_column,
            end_column=n.end_column,
            commit_sha=n.commit_sha,
            parser_type=n.parser_type,
            metadata_json=n.metadata,
        )
        for n in built.nodes.values()
    ]
    for i in range(0, len(node_rows), _BATCH_SIZE):
        db.add_all(node_rows[i : i + _BATCH_SIZE])
        db.flush()

    edge_rows = [
        GraphEdge(
            edge_id=e.edge_id,
            graph_version_id=version.id,
            repository_id=version.repository_id,
            workspace_id=version.workspace_id,
            source_node_id=e.source_node_id,
            target_node_id=e.target_node_id,
            relation_type=e.relation_type.value,
            confidence=e.confidence,
            resolution_method=e.resolution_method.value,
            source_file_path=e.source_file_path,
            source_line=e.source_line,
            metadata_json=e.metadata,
        )
        for e in built.edges.values()
    ]
    for i in range(0, len(edge_rows), _BATCH_SIZE):
        db.add_all(edge_rows[i : i + _BATCH_SIZE])
        db.flush()

    return len(node_rows), len(edge_rows)


def query_graph_nodes(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    query: str | None = None,
    node_types: Sequence[GraphNodeType] | None = None,
    languages: Sequence[str] | None = None,
    file_path: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[GraphNode], int]:
    """Indexed, paginated, workspace-isolated graph node search."""
    stmt = select(GraphNode).where(
        GraphNode.repository_id == repository_id,
        GraphNode.workspace_id == workspace_id,
        GraphNode.graph_version_id == graph_version_id,
    )
    if query and query.strip():
        q = f"%{query.strip()}%"
        stmt = stmt.where(
            or_(
                GraphNode.name.ilike(q),
                GraphNode.qualified_name.ilike(q),
                GraphNode.file_path.ilike(q),
            )
        )
    if node_types:
        stmt = stmt.where(GraphNode.node_type.in_([nt.value for nt in node_types]))
    if languages:
        stmt = stmt.where(GraphNode.language.in_(list(languages)))
    if file_path and file_path.strip():
        stmt = stmt.where(GraphNode.file_path.ilike(f"%{file_path.strip()}%"))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(
                GraphNode.node_type.asc(),
                GraphNode.qualified_name.asc(),
                GraphNode.node_id.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return rows, total


def get_graph_node_by_id(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    node_id: str,
) -> GraphNode | None:
    return db.scalar(
        select(GraphNode).where(
            GraphNode.repository_id == repository_id,
            GraphNode.workspace_id == workspace_id,
            GraphNode.graph_version_id == graph_version_id,
            GraphNode.node_id == node_id,
        )
    )


def get_graph_nodes_by_ids(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    node_ids: Sequence[str],
) -> dict[str, GraphNode]:
    if not node_ids:
        return {}
    rows = db.scalars(
        select(GraphNode).where(
            GraphNode.repository_id == repository_id,
            GraphNode.workspace_id == workspace_id,
            GraphNode.graph_version_id == graph_version_id,
            GraphNode.node_id.in_(list(set(node_ids))),
        )
    ).all()
    return {r.node_id: r for r in rows}


def query_graph_edges(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    source_node_id: str | None = None,
    target_node_id: str | None = None,
    relation_types: Sequence[GraphRelationshipType] | None = None,
    min_confidence: float = 0.0,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[GraphEdge], int]:
    """Indexed, paginated, workspace-isolated graph edge query."""
    stmt = select(GraphEdge).where(
        GraphEdge.repository_id == repository_id,
        GraphEdge.workspace_id == workspace_id,
        GraphEdge.graph_version_id == graph_version_id,
        GraphEdge.confidence >= min_confidence,
    )
    if source_node_id:
        stmt = stmt.where(GraphEdge.source_node_id == source_node_id)
    if target_node_id:
        stmt = stmt.where(GraphEdge.target_node_id == target_node_id)
    if relation_types:
        stmt = stmt.where(GraphEdge.relation_type.in_([rt.value for rt in relation_types]))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(
                GraphEdge.confidence.desc(),
                GraphEdge.relation_type.asc(),
                GraphEdge.edge_id.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return rows, total


def delete_repository_graph_data(db: Session, *, repository_id: UUID) -> None:
    """Explicitly clean up all graph records for a deleted repository (SQLite + PostgreSQL safe)."""
    db.execute(delete(GraphEdge).where(GraphEdge.repository_id == repository_id))
    db.execute(delete(GraphNode).where(GraphNode.repository_id == repository_id))
    db.execute(delete(GraphBuildJob).where(GraphBuildJob.repository_id == repository_id))
    db.execute(
        delete(GraphIndexVersion).where(GraphIndexVersion.repository_id == repository_id)
    )
    invalidate_graph_statistics_cache(repository_id)
