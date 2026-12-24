"""Transparent, deterministic Stage 7 impact scoring and risk classification.

Scoring Methodology (range: 0.0 to 100.0):
This score measures static dependency strength and blast radius — NOT the
probability of a runtime bug.

Formula:
    base_weight = RELATION_BASE_WEIGHT[primary_relation_type]   # 24..38
    depth_factor = 1.0 / (1.0 + 0.55 * (depth - 1))             # 1.0 at depth=1
    confidence_factor = 0.5 + 0.5 * path_confidence             # 0.5..1.0
    static_bonus = 12.0 if all_hops_static_verified else 4.0
    multi_path_bonus = min(15.0, 5.0 * (path_count - 1))
    public_bonus = 10.0 if is_public_interface else 0.0
    direct_bonus = 15.0 if depth == 1 else 0.0

    raw_score = (base_weight * depth_factor * confidence_factor)
                + static_bonus + multi_path_bonus + public_bonus + direct_bonus
    impact_score = round(min(100.0, max(0.0, raw_score)), 2)

Classification:
- CRITICAL: depth == 1 AND (impact_score >= 78.0 OR (is_public_interface AND path_count >= 2))
- HIGH:     depth == 1 OR impact_score >= 60.0
- MEDIUM:   depth >= 2 AND impact_score >= 35.0
- LOW:      depth >= 2 AND impact_score < 35.0
- UNRESOLVED: unresolved symbol or low-confidence unresolved edge
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod
from app.models.impact import ImpactLevel, ImpactType
from app.services.impact.impact_traversal import ImpactedNodeRecord

_RELATION_BASE_WEIGHT: dict[str, float] = {
    GraphRelationshipType.CALLS.value: 38.0,
    GraphRelationshipType.INHERITS.value: 36.0,
    GraphRelationshipType.EXPORTS.value: 34.0,
    GraphRelationshipType.IMPORTS.value: 30.0,
    GraphRelationshipType.REFERENCES.value: 26.0,
}

_STATIC_METHODS: frozenset[str] = frozenset(
    {
        GraphResolutionMethod.AST_STRUCTURAL.value,
        GraphResolutionMethod.STATIC_IMPORT_RESOLVED.value,
        GraphResolutionMethod.STATIC_EXPORT_DECLARED.value,
        GraphResolutionMethod.STATIC_SAME_FILE.value,
        GraphResolutionMethod.STATIC_IMPORTED_SYMBOL.value,
        GraphResolutionMethod.STATIC_CLASS_MEMBER.value,
    }
)


@dataclass(slots=True)
class ScoredImpact:
    impact_level: ImpactLevel
    impact_type: ImpactType
    impact_score: float
    confidence: float
    is_public_interface: bool
    all_static_verified: bool
    path_count: int


def is_public_symbol_name(name: str, node_type: str) -> bool:
    """Heuristic for public vs private symbol naming (Python `_` convention & TS/JS exports)."""
    if node_type in (GraphNodeType.INTERFACE.value, GraphNodeType.TYPE.value):
        return True
    if name.startswith("_") and not (name.startswith("__") and name.endswith("__")):
        return False
    return True


def score_impacted_node(record: ImpactedNodeRecord) -> ScoredImpact:
    """Compute transparent deterministic impact score and classification."""
    depth = max(1, record.depth)
    path_count = 1 + len(record.alternate_paths)
    rel_type = record.primary_relation_type or GraphRelationshipType.REFERENCES.value
    base_weight = _RELATION_BASE_WEIGHT.get(rel_type, 24.0)

    depth_factor = 1.0 / (1.0 + 0.55 * (depth - 1))
    conf = max(0.0, min(1.0, float(record.path_confidence)))
    confidence_factor = 0.5 + 0.5 * conf

    all_static = bool(record.shortest_path) and all(
        hop.resolution_method in _STATIC_METHODS for hop in record.shortest_path
    )
    static_bonus = 12.0 if all_static else 4.0
    multi_path_bonus = min(15.0, 5.0 * (path_count - 1))
    is_public = is_public_symbol_name(record.node.name, record.node.node_type)
    public_bonus = 10.0 if is_public else 0.0
    direct_bonus = 15.0 if depth == 1 else 0.0

    raw_score = (
        (base_weight * depth_factor * confidence_factor)
        + static_bonus
        + multi_path_bonus
        + public_bonus
        + direct_bonus
    )
    score = round(min(100.0, max(0.0, raw_score)), 2)

    impact_type = ImpactType.DIRECT if depth == 1 else ImpactType.INDIRECT

    if conf < 0.35 and not all_static:
        level = ImpactLevel.UNRESOLVED
        impact_type = ImpactType.UNRESOLVED
    elif depth == 1 and (score >= 78.0 or (is_public and path_count >= 2)):
        level = ImpactLevel.CRITICAL
    elif depth == 1 or score >= 60.0:
        level = ImpactLevel.HIGH
    elif score >= 35.0:
        level = ImpactLevel.MEDIUM
    else:
        level = ImpactLevel.LOW

    return ScoredImpact(
        impact_level=level,
        impact_type=impact_type,
        impact_score=score,
        confidence=round(conf, 4),
        is_public_interface=is_public,
        all_static_verified=all_static,
        path_count=path_count,
    )
