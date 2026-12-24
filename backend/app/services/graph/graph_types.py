"""Pure typed data structures and deterministic ID builders for the Stage 6 graph engine."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import networkx as nx

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod


def make_node_id(
    *,
    repository_id: UUID | str,
    source_revision: str,
    node_type: GraphNodeType | str,
    qualified_name: str,
) -> str:
    """Deterministic, stable node ID for a repository revision and entity."""
    nt = node_type.value if isinstance(node_type, GraphNodeType) else str(node_type)
    raw = f"{repository_id}|{source_revision}|{nt}|{qualified_name}"
    return f"gn_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def make_edge_id(
    *,
    source_node_id: str,
    target_node_id: str,
    relation_type: GraphRelationshipType | str,
    source_file_path: str | None = None,
    source_line: int | None = None,
) -> str:
    """Deterministic edge ID supporting multiple relation types between two nodes."""
    rt = (
        relation_type.value
        if isinstance(relation_type, GraphRelationshipType)
        else str(relation_type)
    )
    raw = f"{source_node_id}|{target_node_id}|{rt}|{source_file_path or ''}|{source_line or 0}"
    return f"ge_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


@dataclass(slots=True)
class BuiltNode:
    node_id: str
    node_type: GraphNodeType
    name: str
    qualified_name: str
    file_id: UUID | None = None
    symbol_id: UUID | None = None
    file_path: str | None = None
    language: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    start_column: int | None = None
    end_column: int | None = None
    commit_sha: str | None = None
    parser_type: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BuiltEdge:
    edge_id: str
    source_node_id: str
    target_node_id: str
    relation_type: GraphRelationshipType
    confidence: float = 1.0
    resolution_method: GraphResolutionMethod = GraphResolutionMethod.AST_STRUCTURAL
    source_file_path: str | None = None
    source_line: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractedStaticCall:
    callee_name: str
    receiver_name: str | None
    line_number: int


@dataclass(slots=True)
class ExtractedStaticReference:
    target_name: str
    reference_kind: str  # type_annotation, identifier_ref, decorator, extends, implements
    line_number: int


@dataclass(slots=True)
class ExtractedStaticExport:
    symbol_name: str
    line_number: int


@dataclass(slots=True)
class FileStaticSignals:
    calls: list[ExtractedStaticCall] = field(default_factory=list)
    references: list[ExtractedStaticReference] = field(default_factory=list)
    exports: list[ExtractedStaticExport] = field(default_factory=list)


@dataclass(slots=True)
class BuiltGraphResult:
    graph: nx.MultiDiGraph
    nodes: dict[str, BuiltNode]
    edges: dict[str, BuiltEdge]
    unresolved_count: int
    unresolved_samples: list[dict[str, Any]] = field(default_factory=list)
