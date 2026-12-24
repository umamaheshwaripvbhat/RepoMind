"""Bounded, cycle-safe reverse-dependency traversal for Stage 7 Change-Impact Analysis.

CRITICAL DIRECTION INVARIANT (verified against Stage 6 `graph_resolver.py`):
All dependency edges in RepoMind's MultiDiGraph are oriented:
    dependent (source) ──[CALLS|IMPORTS|INHERITS|REFERENCES|EXPORTS]──▶ dependency (target)

Therefore, when a seed entity changes, affected dependents are discovered via
REVERSE traversal (following incoming edges where `target_node_id IN frontier`
to reach `source_node_id`).

Structural ownership edges (`CONTAINS`, `DEFINES`) are NOT blindly traversed as
dependents; they are used only to map file-level seeds to contained symbols and
to roll up affected symbols to enclosing files/modules.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.graph import GraphEdge, GraphNode, GraphNodeType, GraphRelationshipType
from app.schemas.impact import RelationshipHop
from app.services.graph.graph_storage import get_graph_nodes_by_ids

DEPENDENCY_RELATIONSHIP_TYPES: tuple[GraphRelationshipType, ...] = (
    GraphRelationshipType.CALLS,
    GraphRelationshipType.IMPORTS,
    GraphRelationshipType.INHERITS,
    GraphRelationshipType.REFERENCES,
    GraphRelationshipType.EXPORTS,
)

MAX_PATHS_PER_NODE = 3


@dataclass(slots=True)
class ImpactedNodeRecord:
    node: GraphNode
    depth: int
    shortest_path: list[RelationshipHop] = field(default_factory=list)
    alternate_paths: list[list[RelationshipHop]] = field(default_factory=list)
    seed_node_id: str = ""
    seed_qualified_name: str = ""
    primary_relation_type: str | None = None
    path_confidence: float = 0.0
    is_structural_container: bool = False


@dataclass(slots=True)
class ReverseImpactResult:
    seed_nodes: dict[str, GraphNode]
    impacted: dict[str, ImpactedNodeRecord]
    traversed_edges: list[GraphEdge]
    nodes_visited: int
    edges_traversed: int
    truncated: bool
    warnings: list[str] = field(default_factory=list)


def _expand_file_seeds_to_contained_symbols(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    seed_nodes: dict[str, GraphNode],
) -> dict[str, GraphNode]:
    """When a whole FILE node is seeded, include its contained symbols as propagation seeds."""
    file_seed_ids = [
        nid for nid, node in seed_nodes.items() if node.node_type == GraphNodeType.FILE.value
    ]
    if not file_seed_ids:
        return dict(seed_nodes)

    structural_edges = list(
        db.scalars(
            select(GraphEdge).where(
                GraphEdge.repository_id == repository_id,
                GraphEdge.workspace_id == workspace_id,
                GraphEdge.graph_version_id == graph_version_id,
                GraphEdge.source_node_id.in_(file_seed_ids),
                GraphEdge.relation_type.in_(
                    [GraphRelationshipType.CONTAINS.value, GraphRelationshipType.DEFINES.value]
                ),
            )
        ).all()
    )
    child_ids = sorted({e.target_node_id for e in structural_edges} - set(seed_nodes.keys()))
    if not child_ids:
        return dict(seed_nodes)

    child_nodes = get_graph_nodes_by_ids(
        db,
        repository_id=repository_id,
        workspace_id=workspace_id,
        graph_version_id=graph_version_id,
        node_ids=child_ids[:100],
    )
    expanded = dict(seed_nodes)
    expanded.update(child_nodes)
    return expanded


def _path_confidence(hops: Sequence[RelationshipHop]) -> float:
    if not hops:
        return 1.0
    prod = 1.0
    for h in hops:
        prod *= max(0.0, min(1.0, float(h.confidence)))
    return round(prod, 4)


def propagate_reverse_impact(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    seed_node_ids: Sequence[str],
    max_depth: int = 3,
    max_nodes: int = 120,
    max_edges: int = 400,
    min_confidence: float = 0.3,
    allowed_relationship_types: Sequence[GraphRelationshipType] | None = None,
) -> ReverseImpactResult:
    """Bounded, cycle-safe, deterministic reverse-dependency BFS from changed seed nodes."""
    bounded_depth = max(1, min(int(max_depth), 5))
    bounded_max_nodes = max(1, min(int(max_nodes), 300))
    bounded_max_edges = max(1, min(int(max_edges), 1000))

    raw_seeds = get_graph_nodes_by_ids(
        db,
        repository_id=repository_id,
        workspace_id=workspace_id,
        graph_version_id=graph_version_id,
        node_ids=sorted(set(seed_node_ids)),
    )
    if not raw_seeds:
        return ReverseImpactResult(
            seed_nodes={},
            impacted={},
            traversed_edges=[],
            nodes_visited=0,
            edges_traversed=0,
            truncated=False,
        )

    effective_seeds = _expand_file_seeds_to_contained_symbols(
        db,
        repository_id=repository_id,
        workspace_id=workspace_id,
        graph_version_id=graph_version_id,
        seed_nodes=raw_seeds,
    )

    # Filter allowed relationships strictly to dependency edges (never blindly CONTAINS/DEFINES)
    if allowed_relationship_types:
        dep_rels = [
            rt.value
            for rt in allowed_relationship_types
            if rt in DEPENDENCY_RELATIONSHIP_TYPES
        ]
    else:
        dep_rels = [rt.value for rt in DEPENDENCY_RELATIONSHIP_TYPES]

    if not dep_rels:
        dep_rels = [rt.value for rt in DEPENDENCY_RELATIONSHIP_TYPES]

    known_nodes: dict[str, GraphNode] = dict(effective_seeds)
    seed_set = set(effective_seeds.keys())

    # Also seed the enclosing FILE nodes of changed symbols so IMPORTS edges targeting
    # the file are discovered when a symbol inside that file changes!
    enclosing_file_edges = list(
        db.scalars(
            select(GraphEdge).where(
                GraphEdge.repository_id == repository_id,
                GraphEdge.workspace_id == workspace_id,
                GraphEdge.graph_version_id == graph_version_id,
                GraphEdge.target_node_id.in_(sorted(seed_set)),
                GraphEdge.relation_type.in_(
                    [GraphRelationshipType.CONTAINS.value, GraphRelationshipType.DEFINES.value]
                ),
            )
        ).all()
    )
    enclosing_ids = sorted({e.source_node_id for e in enclosing_file_edges} - seed_set)
    if enclosing_ids:
        enclosing_nodes = get_graph_nodes_by_ids(
            db,
            repository_id=repository_id,
            workspace_id=workspace_id,
            graph_version_id=graph_version_id,
            node_ids=enclosing_ids,
        )
        for nid, node in enclosing_nodes.items():
            if node.node_type == GraphNodeType.FILE.value:
                known_nodes[nid] = node
                seed_set.add(nid)

    # Frontier tracks nodes whose incoming dependency edges we inspect at each hop
    frontier: list[str] = sorted(seed_set)
    depth_by_node: dict[str, int] = {nid: 0 for nid in seed_set}
    paths_by_node: dict[str, list[list[RelationshipHop]]] = defaultdict(list)
    seed_origin_by_node: dict[str, tuple[str, str]] = {
        nid: (nid, known_nodes[nid].qualified_name) for nid in seed_set
    }

    impacted_records: dict[str, ImpactedNodeRecord] = {}
    collected_edges: dict[str, GraphEdge] = {}
    warnings: list[str] = []
    truncated = False
    edges_scanned = 0

    for depth in range(1, bounded_depth + 1):
        if not frontier or len(impacted_records) >= bounded_max_nodes:
            break
        if edges_scanned >= bounded_max_edges:
            truncated = True
            warnings.append(
                f"Traversal reached maximum edge budget ({bounded_max_edges} edges)."
            )
            break

        remaining_edges = bounded_max_edges - edges_scanned
        hop_edges = list(
            db.scalars(
                select(GraphEdge)
                .where(
                    GraphEdge.repository_id == repository_id,
                    GraphEdge.workspace_id == workspace_id,
                    GraphEdge.graph_version_id == graph_version_id,
                    GraphEdge.target_node_id.in_(frontier),
                    GraphEdge.relation_type.in_(dep_rels),
                    GraphEdge.confidence >= min_confidence,
                )
                .order_by(
                    GraphEdge.confidence.desc(),
                    GraphEdge.relation_type.asc(),
                    GraphEdge.edge_id.asc(),
                )
                .limit(remaining_edges)
            ).all()
        )
        if not hop_edges:
            break

        edges_scanned += len(hop_edges)
        missing_source_ids = sorted(
            {e.source_node_id for e in hop_edges if e.source_node_id not in known_nodes}
        )
        if missing_source_ids:
            fetched = get_graph_nodes_by_ids(
                db,
                repository_id=repository_id,
                workspace_id=workspace_id,
                graph_version_id=graph_version_id,
                node_ids=missing_source_ids,
            )
            known_nodes.update(fetched)

        next_frontier_set: set[str] = set()

        for edge in hop_edges:
            src_node = known_nodes.get(edge.source_node_id)
            tgt_node = known_nodes.get(edge.target_node_id)
            if src_node is None or tgt_node is None:
                continue
            # Skip repository root and avoid looping back into changed seeds
            if src_node.node_type == GraphNodeType.REPOSITORY.value:
                continue
            if src_node.node_id in seed_set:
                continue

            hop = RelationshipHop(
                source_node_id=src_node.node_id,
                source_name=src_node.name,
                source_type=src_node.node_type,
                target_node_id=tgt_node.node_id,
                target_name=tgt_node.name,
                target_type=tgt_node.node_type,
                relation_type=edge.relation_type,
                confidence=float(edge.confidence),
                resolution_method=edge.resolution_method,
                source_file_path=edge.source_file_path,
                source_line=edge.source_line,
            )

            # Build path from dependent -> ... -> changed seed (cycle-safe!)
            parent_paths = paths_by_node.get(tgt_node.node_id)
            if parent_paths:
                candidate_path = [hop, *parent_paths[0]]
            else:
                candidate_path = [hop]

            # Cycle check: ensure src_node is not already visited in target's path
            path_node_ids = {h.target_node_id for h in candidate_path}
            if src_node.node_id in path_node_ids:
                continue

            collected_edges[edge.edge_id] = edge

            if src_node.node_id not in impacted_records:
                if len(impacted_records) >= bounded_max_nodes:
                    truncated = True
                    continue
                depth_by_node[src_node.node_id] = depth
                paths_by_node[src_node.node_id].append(candidate_path)
                origin_id, origin_qname = seed_origin_by_node.get(
                    tgt_node.node_id, (tgt_node.node_id, tgt_node.qualified_name)
                )
                seed_origin_by_node[src_node.node_id] = (origin_id, origin_qname)
                impacted_records[src_node.node_id] = ImpactedNodeRecord(
                    node=src_node,
                    depth=depth,
                    shortest_path=candidate_path,
                    alternate_paths=[],
                    seed_node_id=origin_id,
                    seed_qualified_name=origin_qname,
                    primary_relation_type=edge.relation_type,
                    path_confidence=_path_confidence(candidate_path),
                )
                next_frontier_set.add(src_node.node_id)
            else:
                # Deduplicated node reached via an additional independent path
                existing = impacted_records[src_node.node_id]
                sig_new = tuple(
                    (h.source_node_id, h.target_node_id, h.relation_type) for h in candidate_path
                )
                existing_sigs = {
                    tuple((h.source_node_id, h.target_node_id, h.relation_type) for h in p)
                    for p in [existing.shortest_path, *existing.alternate_paths]
                }
                if sig_new not in existing_sigs and len(existing.alternate_paths) < (
                    MAX_PATHS_PER_NODE - 1
                ):
                    existing.alternate_paths.append(candidate_path)
                    paths_by_node[src_node.node_id].append(candidate_path)
                    # Upgrade confidence if the new path has higher static confidence
                    new_conf = _path_confidence(candidate_path)
                    if new_conf > existing.path_confidence:
                        existing.path_confidence = new_conf

        frontier = sorted(next_frontier_set)

    if truncated and not any("maximum" in w.lower() for w in warnings):
        warnings.append(
            f"Impact traversal was bounded at {bounded_max_nodes} nodes / depth {bounded_depth}."
        )

    return ReverseImpactResult(
        seed_nodes=raw_seeds,
        impacted=impacted_records,
        traversed_edges=sorted(collected_edges.values(), key=lambda e: e.edge_id),
        nodes_visited=len(known_nodes),
        edges_traversed=edges_scanned,
        truncated=truncated,
        warnings=warnings,
    )
