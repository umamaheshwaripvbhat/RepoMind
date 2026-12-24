"""Evidence-backed regression test discovery using Stage 6 graph relationships.

Honesty invariants:
- NEVER recommends a test merely because its filename shares words with a changed file.
- Every recommendation requires a verifiable graph relationship (IMPORTS, CALLS,
  REFERENCES, INHERITS) from a recognized test file/symbol to a changed seed or
  an impacted dependency.
- Never executes repository tests or uploaded code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.graph import GraphEdge, GraphNode, GraphNodeType
from app.models.impact import TestRecommendationType
from app.services.impact.impact_traversal import DEPENDENCY_RELATIONSHIP_TYPES, ReverseImpactResult

_PYTHON_TEST_FILE_RE = re.compile(r"^(test_.+\.py|.+_test\.py)$", re.IGNORECASE)
_JS_TS_TEST_FILE_RE = re.compile(
    r"^.+\.(test|spec)\.(ts|tsx|js|jsx|mjs|cjs)$", re.IGNORECASE
)


@dataclass(slots=True)
class DiscoveredTestCandidate:
    test_file_id: UUID | None
    test_file_path: str
    test_name: str | None
    recommendation_type: TestRecommendationType
    confidence: float
    reason: str
    evidence: dict[str, object]


def is_test_file_path(file_path: str | None) -> bool:
    """Return True if path matches standard Python or JS/TS test file conventions."""
    if not file_path:
        return False
    posix = PurePosixPath(file_path)
    name = posix.name
    if _PYTHON_TEST_FILE_RE.match(name) or _JS_TS_TEST_FILE_RE.match(name):
        return True
    parts_lower = {p.lower() for p in posix.parts[:-1]}
    if ("tests" in parts_lower or "__tests__" in parts_lower) and name.endswith(
        (".py", ".ts", ".tsx", ".js", ".jsx")
    ):
        if name.startswith("test_") or "test" in name.lower() or "spec" in name.lower():
            return True
    return False


def is_test_symbol_name(name: str, node_type: str) -> bool:
    if node_type in (GraphNodeType.FUNCTION.value, GraphNodeType.METHOD.value):
        return name.startswith("test_") or name.startswith("Test")
    if node_type == GraphNodeType.CLASS.value:
        return name.startswith("Test") or name.endswith("Test") or name.endswith("Tests")
    return False


def discover_regression_tests(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    graph_version_key: str,
    traversal: ReverseImpactResult,
) -> list[DiscoveredTestCandidate]:
    """Identify regression test candidates grounded strictly in actual graph edges."""
    seed_ids = set(traversal.seed_nodes.keys())
    impacted_ids = set(traversal.impacted.keys())
    seed_file_paths = {n.file_path for n in traversal.seed_nodes.values() if n.file_path}

    # Include FILE nodes of changed seeds and impacted components for IMPORTS matching
    all_target_ids = sorted(seed_ids | impacted_ids)
    if not all_target_ids:
        return []

    # Also fetch FILE nodes corresponding to changed seed files
    if seed_file_paths:
        seed_file_nodes = list(
            db.scalars(
                select(GraphNode).where(
                    GraphNode.repository_id == repository_id,
                    GraphNode.workspace_id == workspace_id,
                    GraphNode.graph_version_id == graph_version_id,
                    GraphNode.node_type == GraphNodeType.FILE.value,
                    GraphNode.file_path.in_(sorted(seed_file_paths)),
                )
            ).all()
        )
        for sfn in seed_file_nodes:
            seed_ids.add(sfn.node_id)
        all_target_ids = sorted(seed_ids | impacted_ids)

    dep_rels = [rt.value for rt in DEPENDENCY_RELATIONSHIP_TYPES]

    # 1. Candidates already discovered in reverse impact traversal that live in test files
    candidates_by_key: dict[tuple[str, str | None], DiscoveredTestCandidate] = {}

    for rec in traversal.impacted.values():
        node = rec.node
        if not is_test_file_path(node.file_path):
            continue
        assert node.file_path is not None
        test_name = (
            node.qualified_name
            if node.node_type != GraphNodeType.FILE.value
            else None
        )
        key = (node.file_path, test_name)
        is_direct = rec.depth == 1
        rec_type = (
            TestRecommendationType.DIRECT_TEST_CANDIDATE
            if is_direct
            else TestRecommendationType.DEPENDENCY_TEST_CANDIDATE
        )
        rel_desc = rec.primary_relation_type or "dependency"
        target_label = (
            rec.shortest_path[0].target_name
            if rec.shortest_path
            else rec.seed_qualified_name
        )
        reason = (
            f"Test {'symbol ' + node.name if test_name else 'module ' + node.file_path} "
            f"has a {rel_desc} relationship to {target_label} "
            f"({'direct' if is_direct else f'depth {rec.depth} transitive'} dependency)."
        )
        candidates_by_key[key] = DiscoveredTestCandidate(
            test_file_id=node.file_id,
            test_file_path=node.file_path,
            test_name=test_name,
            recommendation_type=rec_type,
            confidence=round(float(rec.path_confidence), 4),
            reason=reason,
            evidence={
                "graph_version": graph_version_key,
                "seed_node_id": rec.seed_node_id,
                "seed_qualified_name": rec.seed_qualified_name,
                "source_file_path": node.file_path,
                "source_line": node.start_line,
                "resolution_methods": sorted(
                    {h.resolution_method for h in rec.shortest_path}
                ),
                "path_count": 1 + len(rec.alternate_paths),
                "is_public_interface": False,
                "extra": {
                    "depth": rec.depth,
                    "primary_relation_type": rel_desc,
                    "node_id": node.node_id,
                },
            },
        )

    # 2. Direct incoming dependency edges from ANY test node/file in the graph targeting
    #    changed seeds or impacted nodes (even if traversal depth/node cap stopped early)
    incoming_edges = list(
        db.scalars(
            select(GraphEdge)
            .where(
                GraphEdge.repository_id == repository_id,
                GraphEdge.workspace_id == workspace_id,
                GraphEdge.graph_version_id == graph_version_id,
                GraphEdge.target_node_id.in_(all_target_ids),
                GraphEdge.relation_type.in_(dep_rels),
            )
            .order_by(GraphEdge.confidence.desc(), GraphEdge.edge_id.asc())
            .limit(400)
        ).all()
    )

    source_ids = sorted({e.source_node_id for e in incoming_edges})
    if source_ids:
        src_nodes = {
            n.node_id: n
            for n in db.scalars(
                select(GraphNode).where(
                    GraphNode.repository_id == repository_id,
                    GraphNode.workspace_id == workspace_id,
                    GraphNode.graph_version_id == graph_version_id,
                    GraphNode.node_id.in_(source_ids),
                )
            ).all()
        }

        for edge in incoming_edges:
            src = src_nodes.get(edge.source_node_id)
            if src is None or not is_test_file_path(src.file_path):
                continue
            assert src.file_path is not None
            test_name = (
                src.qualified_name
                if src.node_type != GraphNodeType.FILE.value
                else None
            )
            key = (src.file_path, test_name)
            if key in candidates_by_key:
                continue

            hits_seed = edge.target_node_id in seed_ids
            rec_type = (
                TestRecommendationType.DIRECT_TEST_CANDIDATE
                if hits_seed
                else TestRecommendationType.RELATED_TEST_CANDIDATE
            )
            target_node = traversal.seed_nodes.get(edge.target_node_id) or (
                traversal.impacted[edge.target_node_id].node
                if edge.target_node_id in traversal.impacted
                else None
            )
            target_label = (
                target_node.qualified_name if target_node else edge.target_node_id
            )
            reason = (
                f"Test {'symbol ' + src.name if test_name else 'file ' + src.file_path} "
                f"references {target_label} via {edge.relation_type} "
                f"({edge.resolution_method})."
            )
            candidates_by_key[key] = DiscoveredTestCandidate(
                test_file_id=src.file_id,
                test_file_path=src.file_path,
                test_name=test_name,
                recommendation_type=rec_type,
                confidence=round(float(edge.confidence), 4),
                reason=reason,
                evidence={
                    "graph_version": graph_version_key,
                    "seed_node_id": edge.target_node_id if hits_seed else None,
                    "seed_qualified_name": target_label if hits_seed else None,
                    "source_file_path": edge.source_file_path or src.file_path,
                    "source_line": edge.source_line or src.start_line,
                    "resolution_methods": [edge.resolution_method],
                    "path_count": 1,
                    "is_public_interface": False,
                    "extra": {
                        "relation_type": edge.relation_type,
                        "node_id": src.node_id,
                    },
                },
            )

    # Deterministic priority ordering: DIRECT > DEPENDENCY > RELATED, then confidence desc
    order_rank = {
        TestRecommendationType.DIRECT_TEST_CANDIDATE: 0,
        TestRecommendationType.DEPENDENCY_TEST_CANDIDATE: 1,
        TestRecommendationType.RELATED_TEST_CANDIDATE: 2,
        TestRecommendationType.UNRESOLVED_TEST_COVERAGE: 3,
    }
    ordered = sorted(
        candidates_by_key.values(),
        key=lambda c: (
            order_rank.get(c.recommendation_type, 9),
            -c.confidence,
            c.test_file_path,
            c.test_name or "",
        ),
    )
    return ordered[:60]
