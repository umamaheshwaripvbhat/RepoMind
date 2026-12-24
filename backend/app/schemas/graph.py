"""Pydantic v2 schemas for Stage 6 Architecture Graph & Graph-Enhanced RAG."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.graph import (
    GraphBuildStatus,
    GraphNodeType,
    GraphRelationshipType,
    GraphResolutionMethod,
    GraphVersionStatus,
)
from app.schemas.common import UTCDatetime

GraphTraversalDirection = Literal["incoming", "outgoing", "both"]
GraphExpansionStatus = Literal[
    "disabled",
    "applied",
    "unavailable",
    "stale",
    "no_additional_context",
    "failed_fallback",
]


class GraphNodeSchema(BaseModel):
    id: str
    repository_id: UUID
    workspace_id: UUID
    graph_version_id: UUID
    file_id: UUID | None = None
    symbol_id: UUID | None = None
    node_type: GraphNodeType
    name: str
    qualified_name: str
    file_path: str | None = None
    language: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    start_column: int | None = None
    end_column: int | None = None
    commit_sha: str | None = None
    parser_type: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: UTCDatetime
    updated_at: UTCDatetime


class GraphEdgeSchema(BaseModel):
    id: str
    source_node_id: str
    target_node_id: str
    relation_type: GraphRelationshipType
    repository_id: UUID
    graph_version_id: UUID
    confidence: float = Field(ge=0.0, le=1.0)
    resolution_method: GraphResolutionMethod
    source_file_path: str | None = None
    source_line: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: UTCDatetime


class GraphVersionSchema(BaseModel):
    id: UUID
    version_key: str
    repository_id: UUID
    source_revision: str
    chunk_index_version: str | None = None
    node_count: int
    edge_count: int
    unresolved_edge_count: int
    graph_schema_version: str
    build_status: GraphVersionStatus
    is_active: bool
    build_duration_ms: int
    created_at: UTCDatetime
    published_at: UTCDatetime | None = None


class GraphBuildJobSchema(BaseModel):
    id: UUID
    repository_id: UUID
    graph_version_id: UUID | None = None
    source_revision: str | None = None
    status: GraphBuildStatus
    progress_pct: int = Field(ge=0, le=100)
    current_stage: str
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int
    started_at: UTCDatetime | None = None
    completed_at: UTCDatetime | None = None
    cancelled_at: UTCDatetime | None = None
    created_at: UTCDatetime
    updated_at: UTCDatetime


class GraphStatistics(BaseModel):
    total_nodes: int = 0
    total_edges: int = 0
    files_count: int = 0
    modules_count: int = 0
    classes_count: int = 0
    functions_count: int = 0
    methods_count: int = 0
    interfaces_count: int = 0
    types_count: int = 0
    contains_edges: int = 0
    defines_edges: int = 0
    import_edges: int = 0
    export_edges: int = 0
    call_edges: int = 0
    inheritance_edges: int = 0
    reference_edges: int = 0
    unresolved_relationships: int = 0
    build_duration_ms: int = 0
    graph_version: str | None = None


class GraphOverviewResponse(BaseModel):
    repository_id: UUID
    repository_name: str
    branch: str
    current_source_revision: str | None = None
    graph_available: bool
    is_stale: bool = False
    stale_reason: str | None = None
    active_version: GraphVersionSchema | None = None
    latest_build_job: GraphBuildJobSchema | None = None
    build_status: GraphBuildStatus | Literal["NOT_BUILT"] = "NOT_BUILT"
    node_count: int = 0
    edge_count: int = 0
    statistics: GraphStatistics
    last_updated_at: UTCDatetime | None = None
    static_analysis_disclaimer: str = (
        "Architecture graph relationships are derived from static AST analysis "
        "(Tree-sitter + NetworkX). Dynamic runtime calls, reflection, and late-bound "
        "dispatch cannot be proven statically and are marked with lower confidence or "
        "recorded as unresolved."
    )


class GraphNodeListResponse(BaseModel):
    repository_id: UUID
    graph_version: str | None = None
    total: int
    limit: int
    offset: int
    has_more: bool
    items: list[GraphNodeSchema]


class GraphNodeDetailResponse(BaseModel):
    node: GraphNodeSchema
    graph_version: str
    incoming_count: int
    outgoing_count: int
    incoming_edges: list[GraphEdgeSchema]
    outgoing_edges: list[GraphEdgeSchema]
    related_nodes: list[GraphNodeSchema]


class GraphNeighborResponse(BaseModel):
    repository_id: UUID
    graph_version: str
    center_node: GraphNodeSchema
    direction: GraphTraversalDirection
    max_depth: int
    max_nodes: int
    truncated: bool
    nodes: list[GraphNodeSchema]
    edges: list[GraphEdgeSchema]
    depth_by_node_id: dict[str, int]


class GraphEdgeListResponse(BaseModel):
    repository_id: UUID
    graph_version: str | None = None
    total: int
    limit: int
    offset: int
    has_more: bool
    items: list[GraphEdgeSchema]


class GraphRebuildRequest(BaseModel):
    force_rebuild: bool = False


class GraphRebuildResponse(BaseModel):
    repository_id: UUID
    job: GraphBuildJobSchema
    already_up_to_date: bool = False
    message: str


class GraphExpansionRequest(BaseModel):
    seed_node_ids: list[str] = Field(default_factory=list, max_length=30)
    seed_chunk_ids: list[UUID] = Field(default_factory=list, max_length=30)
    max_depth: int = Field(default=2, ge=1, le=4)
    max_nodes: int = Field(default=30, ge=1, le=150)
    max_expanded_chunks: int = Field(default=6, ge=1, le=20)
    direction: GraphTraversalDirection = "both"
    relation_types: list[GraphRelationshipType] = Field(
        default_factory=lambda: [
            GraphRelationshipType.CALLS,
            GraphRelationshipType.IMPORTS,
            GraphRelationshipType.INHERITS,
            GraphRelationshipType.REFERENCES,
            GraphRelationshipType.CONTAINS,
            GraphRelationshipType.DEFINES,
        ]
    )
    min_confidence: float = Field(default=0.45, ge=0.0, le=1.0)


class GraphExpandedChunkInfo(BaseModel):
    chunk_id: UUID
    file_id: UUID
    file_path: str
    language: str
    symbol_name: str | None = None
    start_line: int
    end_line: int
    seed_node_id: str
    matched_node_id: str
    matched_node_name: str
    matched_node_type: GraphNodeType
    traversal_depth: int
    relationship_types: list[GraphRelationshipType]
    relationship_path: list[str]
    graph_version: str
    expansion_score: float


class GraphExpansionResponse(BaseModel):
    repository_id: UUID
    graph_version: str | None = None
    status: GraphExpansionStatus
    warnings: list[str] = Field(default_factory=list)
    seed_node_ids: list[str] = Field(default_factory=list)
    nodes_visited: int = 0
    edges_traversed: int = 0
    traversal_latency_ms: float = 0.0
    expanded_nodes: list[GraphNodeSchema] = Field(default_factory=list)
    traversed_edges: list[GraphEdgeSchema] = Field(default_factory=list)
    expanded_chunks: list[GraphExpandedChunkInfo] = Field(default_factory=list)
