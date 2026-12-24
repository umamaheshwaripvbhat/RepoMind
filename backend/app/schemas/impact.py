"""Pydantic v2 request and response schemas for Stage 7 Change-Impact Analysis."""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod
from app.models.impact import (
    ChangeSourceType,
    ChangeType,
    ImpactAnalysisStatus,
    ImpactLevel,
    ImpactType,
    PublicInterfaceChangeType,
    TestRecommendationType,
)
from app.models.parsing import SymbolType
from app.schemas.common import UTCDatetime

_SAFE_GIT_REV_RE = re.compile(r"^[A-Za-z0-9._/@~^{}-]{1,128}$")

MAX_UNIFIED_DIFF_BYTES = 512 * 1024
MAX_MANUAL_CHANGES = 100


def _validate_safe_repo_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    if not cleaned:
        raise ValueError("File path cannot be empty.")
    if cleaned.startswith("/") or ".." in cleaned.split("/") or "\x00" in cleaned:
        raise ValueError(f"Unsafe repository file path rejected: {path!r}")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        raise ValueError("File path cannot be empty.")
    if len(cleaned) > 1024:
        raise ValueError("File path exceeds maximum length of 1024 characters.")
    return cleaned


class RelationshipHop(BaseModel):
    """Single directed dependency hop in an impact propagation path."""

    source_node_id: str
    source_name: str
    source_type: GraphNodeType
    target_node_id: str
    target_name: str
    target_type: GraphNodeType
    relation_type: GraphRelationshipType
    confidence: float = Field(ge=0.0, le=1.0)
    resolution_method: GraphResolutionMethod
    source_file_path: str | None = None
    source_line: int | None = Field(default=None, ge=1)


class ImpactEvidence(BaseModel):
    """Structured provenance for an impacted item, test, or API endpoint."""

    graph_version: str | None = None
    seed_node_id: str | None = None
    seed_qualified_name: str | None = None
    source_file_path: str | None = None
    source_line: int | None = Field(default=None, ge=1)
    resolution_methods: list[str] = Field(default_factory=list)
    path_count: int = Field(default=1, ge=1)
    is_public_interface: bool = False
    snippet_preview: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class ChangeSetItem(BaseModel):
    """Normalized representation of a single file or symbol change."""

    change_id: str
    file_id: UUID | None = None
    old_file_path: str | None = None
    new_file_path: str | None = None
    change_type: ChangeType = ChangeType.MODIFIED
    language: str | None = None
    symbol_id: UUID | None = None
    qualified_symbol_name: str | None = None
    symbol_type: SymbolType | None = None
    old_start_line: int | None = Field(default=None, ge=1)
    old_end_line: int | None = Field(default=None, ge=1)
    new_start_line: int | None = Field(default=None, ge=1)
    new_end_line: int | None = Field(default=None, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_paths_and_lines(self) -> ChangeSetItem:
        if self.change_type == ChangeType.ADDED:
            if self.old_file_path is not None or not self.new_file_path:
                raise ValueError(
                    "ADDED change requires old_file_path=None and non-empty new_file_path."
                )
        elif self.change_type == ChangeType.DELETED:
            if not self.old_file_path or self.new_file_path is not None:
                raise ValueError(
                    "DELETED change requires non-empty old_file_path and new_file_path=None."
                )
        elif self.change_type == ChangeType.RENAMED:
            if (
                not self.old_file_path
                or not self.new_file_path
                or self.old_file_path == self.new_file_path
            ):
                raise ValueError(
                    "RENAMED change requires distinct non-empty old_file_path and new_file_path."
                )
        elif self.change_type in (ChangeType.MODIFIED, ChangeType.SIGNATURE_CHANGED):
            if not self.old_file_path or not self.new_file_path:
                raise ValueError(
                    f"{self.change_type.value} change requires both "
                    "old_file_path and new_file_path."
                )

        if (
            self.old_start_line is not None
            and self.old_end_line is not None
            and self.old_end_line < self.old_start_line
        ):
            raise ValueError("old_end_line must be >= old_start_line.")
        if (
            self.new_start_line is not None
            and self.new_end_line is not None
            and self.new_end_line < self.new_start_line
        ):
            raise ValueError("new_end_line must be >= new_start_line.")
        return self


class ChangeSet(BaseModel):
    """Normalized multi-source change set feeding the impact analyzer."""

    id: str
    repository_id: UUID
    workspace_id: UUID
    source_type: ChangeSourceType
    base_revision: str | None = None
    target_revision: str | None = None
    changes: list[ChangeSetItem] = Field(default_factory=list)
    changed_file_count: int = 0
    changed_symbol_count: int = 0
    created_by: UUID | None = None
    created_at: UTCDatetime


class ManualChangeInput(BaseModel):
    """User-selected changed file / symbol / optional line range."""

    file_id: UUID | None = None
    file_path: str = Field(min_length=1, max_length=1024)
    symbol_id: UUID | None = None
    qualified_symbol_name: str | None = Field(default=None, max_length=512)
    symbol_name: str | None = Field(default=None, max_length=255)
    change_type: ChangeType = ChangeType.MODIFIED
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)

    @field_validator("file_path")
    @classmethod
    def check_path(cls, value: str) -> str:
        return _validate_safe_repo_path(value)

    @model_validator(mode="after")
    def check_line_bounds(self) -> ManualChangeInput:
        if (
            self.start_line is not None
            and self.end_line is not None
            and self.end_line < self.start_line
        ):
            raise ValueError("end_line must be greater than or equal to start_line.")
        return self


class ImpactAnalysisConfig(BaseModel):
    """Bounded traversal and optional explanation configuration."""

    max_depth: int = Field(default=3, ge=1, le=5)
    max_nodes: int = Field(default=120, ge=1, le=300)
    max_edges: int = Field(default=400, ge=1, le=1000)
    min_confidence: float = Field(default=0.3, ge=0.0, le=1.0)
    allowed_relationship_types: list[GraphRelationshipType] | None = None
    enable_ai_explanation: bool = False


class ImpactAnalysisRequest(BaseModel):
    """Request body for POST /api/v1/repos/{repository_id}/impact-analyses."""

    source_type: ChangeSourceType = ChangeSourceType.MANUAL_SELECTION
    base_revision: str | None = Field(default=None, max_length=128)
    target_revision: str | None = Field(default=None, max_length=128)
    manual_changes: list[ManualChangeInput] = Field(default_factory=list)
    unified_diff: str | None = None
    config: ImpactAnalysisConfig = Field(default_factory=ImpactAnalysisConfig)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("base_revision", "target_revision")
    @classmethod
    def check_git_rev(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if cleaned.startswith("-") or not _SAFE_GIT_REV_RE.match(cleaned):
            raise ValueError(f"Invalid Git revision specifier: {value!r}")
        return cleaned

    @model_validator(mode="after")
    def validate_source_inputs(self) -> ImpactAnalysisRequest:
        if self.source_type == ChangeSourceType.GIT_DIFF:
            if not self.base_revision or not self.target_revision:
                raise ValueError(
                    "Both base_revision and target_revision are required for git_diff analysis."
                )
        elif self.source_type == ChangeSourceType.MANUAL_SELECTION:
            if not self.manual_changes:
                raise ValueError(
                    "At least one changed file or symbol is required for manual_selection analysis."
                )
            if len(self.manual_changes) > MAX_MANUAL_CHANGES:
                raise ValueError(
                    f"At most {MAX_MANUAL_CHANGES} manual change items are allowed per analysis."
                )
        elif self.source_type == ChangeSourceType.UNIFIED_DIFF:
            if not self.unified_diff or not self.unified_diff.strip():
                raise ValueError("unified_diff text is required for unified_diff analysis.")
            if len(self.unified_diff.encode("utf-8")) > MAX_UNIFIED_DIFF_BYTES:
                raise ValueError(
                    f"Unified diff exceeds maximum allowed size of {MAX_UNIFIED_DIFF_BYTES} bytes."
                )
        return self


class ImpactAnalysisResponse(BaseModel):
    """Summary representation of a Change-Impact Analysis run."""

    id: UUID
    repository_id: UUID
    workspace_id: UUID
    created_by: UUID | None = None
    status: ImpactAnalysisStatus
    current_stage: str
    progress_pct: int = Field(ge=0, le=100)
    analysis_type: ChangeSourceType
    base_revision: str | None = None
    target_revision: str | None = None
    base_graph_version_id: UUID | None = None
    target_graph_version_id: UUID | None = None
    total_changed_files: int = 0
    total_changed_symbols: int = 0
    total_affected_nodes: int = 0
    total_affected_files: int = 0
    total_affected_modules: int = 0
    direct_impact_count: int = 0
    indirect_impact_count: int = 0
    critical_impact_count: int = 0
    high_impact_count: int = 0
    medium_impact_count: int = 0
    low_impact_count: int = 0
    unresolved_count: int = 0
    test_recommendations_count: int = 0
    api_endpoints_count: int = 0
    nodes_visited: int = 0
    edges_traversed: int = 0
    analysis_duration_ms: int = 0
    summary: str | None = None
    warnings: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    events_url: str
    started_at: UTCDatetime | None = None
    completed_at: UTCDatetime | None = None
    cancelled_at: UTCDatetime | None = None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class ChangeImpactItemSchema(BaseModel):
    """Individual impacted code entity with deterministic score and path evidence."""

    id: UUID
    analysis_id: UUID
    affected_node_id: str
    affected_file_id: UUID | None = None
    entity_name: str
    qualified_name: str
    node_type: GraphNodeType
    file_path: str | None = None
    language: str | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    impact_level: ImpactLevel
    impact_type: ImpactType
    impact_score: float = Field(ge=0.0, le=100.0)
    confidence: float = Field(ge=0.0, le=1.0)
    traversal_depth: int = Field(ge=0)
    primary_relationship_type: GraphRelationshipType | None = None
    relationship_path: list[RelationshipHop] = Field(default_factory=list, max_length=10)
    alternate_paths: list[list[RelationshipHop]] = Field(default_factory=list, max_length=5)
    evidence: ImpactEvidence
    explanation: str
    created_at: UTCDatetime


class ChangeImpactTestRecommendationSchema(BaseModel):
    """Evidence-backed regression test recommendation."""

    id: UUID
    analysis_id: UUID
    test_file_id: UUID | None = None
    test_file_path: str
    test_name: str | None = None
    recommendation_type: TestRecommendationType
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: ImpactEvidence
    reason: str
    created_at: UTCDatetime


class ChangeImpactApiEndpointSchema(BaseModel):
    """Statically identifiable affected API endpoint or public interface."""

    id: UUID
    analysis_id: UUID
    affected_node_id: str | None = None
    http_method: str | None = None
    route_path: str | None = None
    interface_change_type: PublicInterfaceChangeType
    source_file_id: UUID | None = None
    source_file_path: str
    start_line: int | None = None
    end_line: int | None = None
    related_symbol: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    relationship_path: list[RelationshipHop] = Field(default_factory=list)
    evidence: ImpactEvidence
    created_at: UTCDatetime


class ImpactGraphNodeView(BaseModel):
    """Node payload for the React Flow Change-Impact visualization."""

    id: str
    name: str
    qualified_name: str
    node_type: GraphNodeType
    role: Literal["seed", "direct", "indirect", "unresolved", "test"]
    impact_level: ImpactLevel | None = None
    impact_score: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    depth: int = Field(default=0, ge=0)
    file_id: UUID | None = None
    file_path: str | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)


class ImpactGraphEdgeView(BaseModel):
    """Edge payload for the React Flow Change-Impact visualization."""

    id: str
    source_node_id: str
    target_node_id: str
    relation_type: GraphRelationshipType
    confidence: float = Field(ge=0.0, le=1.0)
    resolution_method: GraphResolutionMethod
    source_file_path: str | None = None
    source_line: int | None = Field(default=None, ge=1)


class ImpactAnalysisDetailResponse(ImpactAnalysisResponse):
    """Full Change-Impact Analysis report including change set, timings, AI explanation & graph."""

    repository_name: str
    target_graph_version_key: str | None = None
    base_graph_version_key: str | None = None
    change_set_metadata: dict[str, Any] = Field(default_factory=dict)
    stage_timings_ms: dict[str, Any] = Field(default_factory=dict)
    ai_explanation: str | None = None
    ai_explanation_metadata: dict[str, Any] = Field(default_factory=dict)
    scoring_methodology: str = (
        "Deterministic impact score (0-100) reflects static dependency strength "
        "(relationship type weight, hop depth decay, static resolution confidence, "
        "independent path count, and public-interface visibility). It is NOT a "
        "probability of runtime failure."
    )
    static_analysis_disclaimer: str = (
        "Change-impact findings are derived from static AST and dependency graph "
        "analysis. Dynamic runtime dispatch, reflection, and unindexed external "
        "callers cannot be proven statically."
    )
    graph_nodes: list[ImpactGraphNodeView] = Field(default_factory=list)
    graph_edges: list[ImpactGraphEdgeView] = Field(default_factory=list)


class ImpactAnalysisListResponse(BaseModel):
    repository_id: UUID
    total: int
    limit: int
    offset: int
    has_more: bool
    items: list[ImpactAnalysisResponse]


class ImpactAnalysisItemsResponse(BaseModel):
    analysis_id: UUID
    total: int
    limit: int
    offset: int
    has_more: bool
    items: list[ChangeImpactItemSchema]


class ImpactAnalysisTestsResponse(BaseModel):
    analysis_id: UUID
    total: int
    message: str | None = None
    items: list[ChangeImpactTestRecommendationSchema]


class ImpactAnalysisApisResponse(BaseModel):
    analysis_id: UUID
    total: int
    discovery_note: str | None = None
    items: list[ChangeImpactApiEndpointSchema]


class ImpactAnalysisProgressEvent(BaseModel):
    """SSE progress event for GET /api/v1/repos/{repository_id}/impact-analyses/{id}/events."""

    event_id: str
    sequence: int
    analysis_id: UUID
    repository_id: UUID
    status: ImpactAnalysisStatus
    stage: str
    progress_pct: int = Field(ge=0, le=100)
    message: str
    error_message: str | None = None
    timestamp: UTCDatetime


# Re-export GraphNodeType for convenience in route query validation
__all__ = [
    "ChangeImpactApiEndpointSchema",
    "ChangeImpactItemSchema",
    "ChangeImpactTestRecommendationSchema",
    "ChangeSet",
    "ChangeSetItem",
    "ChangeSourceType",
    "ChangeType",
    "GraphNodeType",
    "GraphRelationshipType",
    "ImpactAnalysisApisResponse",
    "ImpactAnalysisConfig",
    "ImpactAnalysisDetailResponse",
    "ImpactAnalysisItemsResponse",
    "ImpactAnalysisListResponse",
    "ImpactAnalysisProgressEvent",
    "ImpactAnalysisRequest",
    "ImpactAnalysisResponse",
    "ImpactAnalysisStatus",
    "ImpactAnalysisTestsResponse",
    "ImpactEvidence",
    "ImpactGraphEdgeView",
    "ImpactGraphNodeView",
    "ImpactLevel",
    "ImpactType",
    "ManualChangeInput",
    "PublicInterfaceChangeType",
    "RelationshipHop",
    "TestRecommendationType",
]
