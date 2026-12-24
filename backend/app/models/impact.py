"""Stage 7 ORM models: ChangeImpactAnalysis, ChangeImpactItem, TestRecommendation, ApiEndpoint."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class ChangeSourceType(StrEnum):
    GIT_DIFF = "git_diff"
    MANUAL_SELECTION = "manual_selection"
    UNIFIED_DIFF = "unified_diff"


class ChangeType(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"
    SIGNATURE_CHANGED = "signature_changed"


class ImpactAnalysisStatus(StrEnum):
    QUEUED = "QUEUED"
    LOADING_CHANGE_SET = "LOADING_CHANGE_SET"
    RESOLVING_CHANGED_SYMBOLS = "RESOLVING_CHANGED_SYMBOLS"
    LOADING_GRAPH_VERSIONS = "LOADING_GRAPH_VERSIONS"
    BUILDING_SEED_SET = "BUILDING_SEED_SET"
    TRAVERSING_DEPENDENCIES = "TRAVERSING_DEPENDENCIES"
    CLASSIFYING_IMPACT = "CLASSIFYING_IMPACT"
    DISCOVERING_TESTS = "DISCOVERING_TESTS"
    DISCOVERING_APIS = "DISCOVERING_APIS"
    BUILDING_EXPLANATIONS = "BUILDING_EXPLANATIONS"
    PERSISTING_RESULTS = "PERSISTING_RESULTS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_IMPACT_ANALYSIS_STATES: frozenset[ImpactAnalysisStatus] = frozenset(
    {
        ImpactAnalysisStatus.COMPLETED,
        ImpactAnalysisStatus.FAILED,
        ImpactAnalysisStatus.CANCELLED,
    }
)


class ImpactLevel(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNRESOLVED = "UNRESOLVED"


class ImpactType(StrEnum):
    DIRECT = "direct"
    INDIRECT = "indirect"
    STRUCTURAL_CONTAINER = "structural_container"
    UNRESOLVED = "unresolved"


class TestRecommendationType(StrEnum):
    DIRECT_TEST_CANDIDATE = "DIRECT_TEST_CANDIDATE"
    DEPENDENCY_TEST_CANDIDATE = "DEPENDENCY_TEST_CANDIDATE"
    RELATED_TEST_CANDIDATE = "RELATED_TEST_CANDIDATE"
    UNRESOLVED_TEST_COVERAGE = "UNRESOLVED_TEST_COVERAGE"


class PublicInterfaceChangeType(StrEnum):
    PUBLIC_API_CHANGE = "public_api_change"
    EXPORTED_INTERFACE_CHANGE = "exported_interface_change"
    FUNCTION_SIGNATURE_CHANGE = "function_signature_change"
    INTERNAL_IMPLEMENTATION_CHANGE = "internal_implementation_change"
    DEPENDENCY_ONLY_CHANGE = "dependency_only_change"


class ChangeImpactAnalysis(Base):
    """Persistent, versioned Change-Impact Analysis run and summary report."""

    __tablename__ = "change_impact_analyses"
    __table_args__ = (
        Index("ix_impact_analyses_repo_created", "repository_id", "created_at"),
        Index("ix_impact_analyses_repo_status", "repository_id", "status"),
        Index("ix_impact_analyses_workspace_repo", "workspace_id", "repository_id"),
        Index("ix_impact_analyses_idempotency", "repository_id", "idempotency_key"),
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
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=ImpactAnalysisStatus.QUEUED.value
    )
    current_stage: Mapped[str] = mapped_column(
        String(40), nullable=False, default=ImpactAnalysisStatus.QUEUED.value
    )
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    analysis_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ChangeSourceType.MANUAL_SELECTION.value
    )
    base_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_revision: Mapped[str | None] = mapped_column(String(128), nullable=True)
    base_graph_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_graph_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("graph_index_versions.id", ondelete="SET NULL"),
        nullable=True,
    )

    change_set_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )

    total_changed_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_changed_symbols: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_affected_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_affected_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_affected_modules: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    direct_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    indirect_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    critical_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    medium_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    low_impact_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unresolved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    test_recommendations_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_endpoints_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    nodes_visited: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    edges_traversed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    analysis_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage_timings_ms: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )

    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_explanation_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    warnings: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)

    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ChangeImpactItem(Base):
    """Deduplicated affected code entity with explainable dependency path & score."""

    __tablename__ = "change_impact_items"
    __table_args__ = (
        Index("ix_impact_items_analysis_level", "analysis_id", "impact_level"),
        Index("ix_impact_items_analysis_score", "analysis_id", "impact_score"),
        Index("ix_impact_items_analysis_node", "analysis_id", "affected_node_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    analysis_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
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

    affected_node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    affected_file_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    entity_name: Mapped[str] = mapped_column(String(255), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    node_type: Mapped[str] = mapped_column(String(32), nullable=False)
    file_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)

    impact_level: Mapped[str] = mapped_column(String(24), nullable=False)
    impact_type: Mapped[str] = mapped_column(String(32), nullable=False)
    impact_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    traversal_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    primary_relationship_type: Mapped[str | None] = mapped_column(String(32), nullable=True)

    relationship_path: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    alternate_paths: Mapped[list[list[dict[str, Any]]]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class ChangeImpactTestRecommendation(Base):
    """Evidence-backed regression test recommendation linked to an impact analysis."""

    __tablename__ = "change_impact_test_recommendations"
    __table_args__ = (
        Index("ix_impact_tests_analysis_type", "analysis_id", "recommendation_type"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    analysis_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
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

    test_file_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    test_file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    test_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    recommendation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class ChangeImpactApiEndpoint(Base):
    """Statically identifiable affected API endpoint or public exported interface."""

    __tablename__ = "change_impact_api_endpoints"
    __table_args__ = (
        Index("ix_impact_apis_analysis_method", "analysis_id", "http_method"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    analysis_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("change_impact_analyses.id", ondelete="CASCADE"),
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

    affected_node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    http_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    route_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    interface_change_type: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default=PublicInterfaceChangeType.DEPENDENCY_ONLY_CHANGE.value,
    )
    source_file_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    related_symbol: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    relationship_path: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
