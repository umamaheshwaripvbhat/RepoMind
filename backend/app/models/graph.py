"""Stage 6 ORM models: GraphIndexVersion, GraphBuildJob, GraphNode, GraphEdge."""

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


class GraphNodeType(StrEnum):
    REPOSITORY = "repository"
    FILE = "file"
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    INTERFACE = "interface"
    TYPE = "type"


class GraphRelationshipType(StrEnum):
    CONTAINS = "CONTAINS"
    IMPORTS = "IMPORTS"
    EXPORTS = "EXPORTS"
    CALLS = "CALLS"
    INHERITS = "INHERITS"
    REFERENCES = "REFERENCES"
    DEFINES = "DEFINES"


class GraphResolutionMethod(StrEnum):
    """Explicit static analysis provenance for every graph edge."""

    AST_STRUCTURAL = "ast_structural"
    STATIC_IMPORT_RESOLVED = "static_import_resolved"
    STATIC_EXPORT_DECLARED = "static_export_declared"
    STATIC_SAME_FILE = "static_same_file"
    STATIC_IMPORTED_SYMBOL = "static_imported_symbol"
    STATIC_CLASS_MEMBER = "static_class_member"
    INFERRED_UNIQUE_SYMBOL = "inferred_unique_symbol"
    INFERRED_AMBIGUOUS = "inferred_ambiguous"
    UNRESOLVED_EXTERNAL = "unresolved_external"
    UNRESOLVED_INTERNAL = "unresolved_internal"


class GraphBuildStatus(StrEnum):
    QUEUED = "QUEUED"
    LOADING_PARSED_DATA = "LOADING_PARSED_DATA"
    BUILDING_NODES = "BUILDING_NODES"
    RESOLVING_IMPORTS = "RESOLVING_IMPORTS"
    RESOLVING_RELATIONSHIPS = "RESOLVING_RELATIONSHIPS"
    VALIDATING_GRAPH = "VALIDATING_GRAPH"
    PERSISTING_GRAPH = "PERSISTING_GRAPH"
    PUBLISHING_VERSION = "PUBLISHING_VERSION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_GRAPH_BUILD_STATES: frozenset[GraphBuildStatus] = frozenset(
    {
        GraphBuildStatus.COMPLETED,
        GraphBuildStatus.FAILED,
        GraphBuildStatus.CANCELLED,
    }
)


class GraphVersionStatus(StrEnum):
    BUILDING = "BUILDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class GraphIndexVersion(Base):
    """Immutable versioned metadata for each repository architecture graph build."""

    __tablename__ = "graph_index_versions"
    __table_args__ = (
        Index("ix_graph_versions_repo_active", "repository_id", "is_active"),
        Index("ix_graph_versions_repo_revision", "repository_id", "source_revision"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    version_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_revision: Mapped[str] = mapped_column(String(128), nullable=False)
    chunk_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    graph_schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    build_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=GraphVersionStatus.BUILDING.value
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    node_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    edge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unresolved_edge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    build_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    statistics: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class GraphBuildJob(Base):
    """Durable Celery background job tracking architecture graph build stages & errors."""

    __tablename__ = "graph_build_jobs"
    __table_args__ = (
        Index("ix_graph_build_jobs_repo_created", "repository_id", "created_at"),
        Index("ix_graph_build_jobs_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    triggered_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    graph_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    celery_task_id: Mapped[str | None] = mapped_column(String(155), index=True, nullable=True)
    source_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    force_rebuild: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=GraphBuildStatus.QUEUED.value
    )
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_stage: Mapped[str] = mapped_column(
        String(60), nullable=False, default=GraphBuildStatus.QUEUED.value
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class GraphNode(Base):
    """Typed entity node belonging to a specific published or staging GraphIndexVersion.

    `node_id` is deterministic and stable for the same `(repository_id, source_revision,
    node_type, qualified_name)`, while `row_id` is the internal table PK so rebuilding the
    same revision into a new `graph_version_id` never collides with the live version.
    """

    __tablename__ = "graph_nodes"
    __table_args__ = (
        UniqueConstraint("graph_version_id", "node_id", name="uq_graph_nodes_version_node_id"),
        Index("ix_graph_nodes_repo_ver_type", "repository_id", "graph_version_id", "node_type"),
        Index("ix_graph_nodes_ver_file", "graph_version_id", "file_path"),
        Index("ix_graph_nodes_ver_name", "graph_version_id", "name"),
        Index("ix_graph_nodes_ver_qname", "graph_version_id", "qualified_name"),
        Index("ix_graph_nodes_ver_symbol", "graph_version_id", "symbol_id"),
    )

    row_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    graph_version_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("graph_index_versions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    symbol_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_symbols.id", ondelete="SET NULL"),
        nullable=True,
    )
    node_type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(String(40), nullable=True)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_column: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_column: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parser_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONVariant, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class GraphEdge(Base):
    """Typed directed relationship edge in a versioned architecture MultiDiGraph."""

    __tablename__ = "graph_edges"
    __table_args__ = (
        UniqueConstraint("graph_version_id", "edge_id", name="uq_graph_edges_version_edge_id"),
        Index("ix_graph_edges_ver_source", "graph_version_id", "source_node_id"),
        Index("ix_graph_edges_ver_target", "graph_version_id", "target_node_id"),
        Index("ix_graph_edges_ver_rel", "graph_version_id", "relation_type"),
        Index("ix_graph_edges_repo_ver", "repository_id", "graph_version_id"),
    )

    row_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    edge_id: Mapped[str] = mapped_column(String(64), nullable=False)
    graph_version_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("graph_index_versions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    resolution_method: Mapped[str] = mapped_column(
        String(40), nullable=False, default=GraphResolutionMethod.AST_STRUCTURAL.value
    )
    source_file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONVariant, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
