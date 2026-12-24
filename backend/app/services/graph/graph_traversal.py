"""Bounded, cycle-safe, deterministic multi-hop graph traversal over versioned PostgreSQL storage.

Performs hop-by-hop batched edge queries instead of loading an entire repository graph
into memory, guaranteeing predictable latency and memory limits on large repositories.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.graph import GraphEdge, GraphNode, GraphNodeType, GraphRelationshipType
from app.schemas.graph import GraphTraversalDirection
from app.services.graph.graph_storage import get_graph_nodes_by_ids


@dataclass(slots=True)
class TraversalStepInfo:
    seed_node_id: str
    depth: int
    relation_types: list[GraphRelationshipType] = field(default_factory=list)
    path_node_ids: list[str] = field(default_factory=list)
    score: float = 0.0


@dataclass(slots=True)
class TraversalResult:
    nodes: dict[str, GraphNode]
    edges: list[GraphEdge]
    depth_by_node_id: dict[str, int]
    step_by_node_id: dict[str, TraversalStepInfo]
    nodes_visited: int
    edges_traversed: int
    truncated: bool


_RELATION_WEIGHTS: dict[str, float] = {
    GraphRelationshipType.CALLS.value: 1.0,
    GraphRelationshipType.INHERITS.value: 0.95,
    GraphRelationshipType.IMPORTS.value: 0.85,
    GraphRelationshipType.REFERENCES.value: 0.8,
    GraphRelationshipType.EXPORTS.value: 0.75,
    GraphRelationshipType.DEFINES.value: 0.7,
    GraphRelationshipType.CONTAINS.value: 0.55,
}


def traverse_neighborhood(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    seed_node_ids: Sequence[str],
    direction: GraphTraversalDirection = "both",
    max_depth: int = 2,
    max_nodes: int = 40,
    relation_types: Sequence[GraphRelationshipType] | None = None,
    node_types: Sequence[GraphNodeType] | None = None,
    min_confidence: float = 0.0,
) -> TraversalResult:
    """Run deterministic, cycle-safe, bounded BFS from one or more seed nodes."""
    bounded_depth = max(1, min(int(max_depth), 4))
    bounded_max_nodes = max(1, min(int(max_nodes), 200))
    unique_seeds = sorted(set(seed_node_ids))

    seed_nodes = get_graph_nodes_by_ids(
        db,
        repository_id=repository_id,
        workspace_id=workspace_id,
        graph_version_id=graph_version_id,
        node_ids=unique_seeds,
    )
    if not seed_nodes:
        return TraversalResult(
            nodes={},
            edges=[],
            depth_by_node_id={},
            step_by_node_id={},
            nodes_visited=0,
            edges_traversed=0,
            truncated=False,
        )

    visited_nodes: dict[str, GraphNode] = dict(seed_nodes)
    depth_by_node: dict[str, int] = {nid: 0 for nid in seed_nodes}
    step_by_node: dict[str, TraversalStepInfo] = {
        nid: TraversalStepInfo(seed_node_id=nid, depth=0, path_node_ids=[nid], score=1.0)
        for nid in seed_nodes
    }

    collected_edges: dict[str, GraphEdge] = {}
    frontier: list[str] = sorted(seed_nodes.keys())
    allowed_rels = [rt.value for rt in relation_types] if relation_types else None
    allowed_ntypes = {nt.value for nt in node_types} if node_types else None
    truncated = False
    edges_scanned = 0

    for depth in range(1, bounded_depth + 1):
        if not frontier or len(visited_nodes) >= bounded_max_nodes:
            break

        edge_stmt = select(GraphEdge).where(
            GraphEdge.repository_id == repository_id,
            GraphEdge.workspace_id == workspace_id,
            GraphEdge.graph_version_id == graph_version_id,
            GraphEdge.confidence >= min_confidence,
        )
        if direction == "outgoing":
            edge_stmt = edge_stmt.where(GraphEdge.source_node_id.in_(frontier))
        elif direction == "incoming":
            edge_stmt = edge_stmt.where(GraphEdge.target_node_id.in_(frontier))
        else:
            edge_stmt = edge_stmt.where(
                or_(
                    GraphEdge.source_node_id.in_(frontier),
                    GraphEdge.target_node_id.in_(frontier),
                )
            )
        if allowed_rels:
            edge_stmt = edge_stmt.where(GraphEdge.relation_type.in_(allowed_rels))

        # Deterministic edge ordering + hard safety cap per hop
        hop_edges = list(
            db.scalars(
                edge_stmt.order_by(
                    GraphEdge.confidence.desc(),
                    GraphEdge.relation_type.asc(),
                    GraphEdge.edge_id.asc(),
                ).limit(bounded_max_nodes * 8)
            ).all()
        )
        edges_scanned += len(hop_edges)

        frontier_set = set(frontier)
        candidate_next_ids: list[str] = []
        edge_candidates: list[tuple[str, str, GraphEdge]] = []
        for edge in hop_edges:
            if edge.source_node_id in frontier_set and direction in ("outgoing", "both"):
                edge_candidates.append((edge.source_node_id, edge.target_node_id, edge))
                if edge.target_node_id not in visited_nodes:
                    candidate_next_ids.append(edge.target_node_id)
            if edge.target_node_id in frontier_set and direction in ("incoming", "both"):
                edge_candidates.append((edge.target_node_id, edge.source_node_id, edge))
                if edge.source_node_id not in visited_nodes:
                    candidate_next_ids.append(edge.source_node_id)

        fetched_neighbors = get_graph_nodes_by_ids(
            db,
            repository_id=repository_id,
            workspace_id=workspace_id,
            graph_version_id=graph_version_id,
            node_ids=candidate_next_ids,
        )

        next_frontier: list[str] = []
        for from_id, to_id, edge in edge_candidates:
            if to_id in visited_nodes:
                collected_edges[edge.edge_id] = edge
                continue

            neighbor = fetched_neighbors.get(to_id)
            if neighbor is None:
                continue
            if allowed_ntypes is not None and neighbor.node_type not in allowed_ntypes:
                continue

            if len(visited_nodes) >= bounded_max_nodes:
                truncated = True
                break

            parent_step = step_by_node[from_id]
            rel_enum = GraphRelationshipType(edge.relation_type)
            rel_weight = _RELATION_WEIGHTS.get(edge.relation_type, 0.5)
            # Explainable hop-decayed expansion score in (0, 1]
            hop_score = round((rel_weight * float(edge.confidence)) / float(depth), 4)

            visited_nodes[to_id] = neighbor
            depth_by_node[to_id] = depth
            step_by_node[to_id] = TraversalStepInfo(
                seed_node_id=parent_step.seed_node_id,
                depth=depth,
                relation_types=[*parent_step.relation_types, rel_enum],
                path_node_ids=[*parent_step.path_node_ids, to_id],
                score=hop_score,
            )
            collected_edges[edge.edge_id] = edge
            next_frontier.append(to_id)

        frontier = sorted(set(next_frontier))

    # Keep only edges whose endpoints are both inside the returned bounded subgraph
    final_edges = sorted(
        [
            e
            for e in collected_edges.values()
            if e.source_node_id in visited_nodes and e.target_node_id in visited_nodes
        ],
        key=lambda e: (-float(e.confidence), e.relation_type, e.edge_id),
    )

    return TraversalResult(
        nodes=visited_nodes,
        edges=final_edges,
        depth_by_node_id=depth_by_node,
        step_by_node_id=step_by_node,
        nodes_visited=len(visited_nodes),
        edges_traversed=edges_scanned,
        truncated=truncated,
    )
