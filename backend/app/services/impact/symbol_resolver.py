"""Deterministic resolution of ChangeSetItems to Stage 6 GraphNode seeds.

Resolution honesty rules:
- Never resolve symbols by bare name alone across the repository.
- Match using exact (file_path, symbol_id, qualified_name, line_range).
- Resolve deleted symbols against base_graph_version when available.
- Explicitly record unresolved changes rather than silently guessing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.graph import GraphNode, GraphNodeType
from app.models.impact import ChangeType
from app.schemas.impact import ChangeSet, ChangeSetItem


@dataclass(slots=True)
class ResolvedSeed:
    node: GraphNode
    change_item: ChangeSetItem
    graph_version_id: UUID
    resolution_source: str  # "target_graph" | "base_graph"


@dataclass(slots=True)
class UnresolvedChange:
    change_item: ChangeSetItem
    reason: str


@dataclass(slots=True)
class SeedResolutionResult:
    seeds: list[ResolvedSeed] = field(default_factory=list)
    unresolved: list[UnresolvedChange] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _load_nodes_for_paths(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    file_paths: set[str],
) -> list[GraphNode]:
    if not file_paths:
        return []
    return list(
        db.scalars(
            select(GraphNode).where(
                GraphNode.repository_id == repository_id,
                GraphNode.workspace_id == workspace_id,
                GraphNode.graph_version_id == graph_version_id,
                GraphNode.file_path.in_(sorted(file_paths)),
            )
        ).all()
    )


def _match_change_in_nodes(
    item: ChangeSetItem, nodes_for_file: list[GraphNode]
) -> tuple[list[GraphNode], str | None]:
    """Match a single ChangeSetItem against graph nodes belonging strictly to its file."""
    display_path = item.new_file_path or item.old_file_path or "<unknown>"
    if not nodes_for_file:
        return [], f"No graph nodes found for file '{display_path}'."

    file_nodes = [n for n in nodes_for_file if n.node_type == GraphNodeType.FILE.value]
    symbol_nodes = [n for n in nodes_for_file if n.node_type != GraphNodeType.FILE.value]

    # 1. Exact symbol_id stored in node metadata
    if item.symbol_id is not None:
        sym_id_str = str(item.symbol_id)
        exact = [
            n for n in symbol_nodes if str((n.metadata_json or {}).get("symbol_id")) == sym_id_str
        ]
        if exact:
            return exact, None

    # 2. Exact qualified_name match within the same file
    if item.qualified_symbol_name:
        exact_q = [n for n in symbol_nodes if n.qualified_name == item.qualified_symbol_name]
        if len(exact_q) == 1:
            return exact_q, None
        if len(exact_q) > 1:
            return [], (
                f"Ambiguous qualified symbol '{item.qualified_symbol_name}' in "
                f"'{item.new_file_path}' ({len(exact_q)} matching nodes)."
            )
        return [], (
            f"Symbol '{item.qualified_symbol_name}' was not found in graph for "
            f"'{item.new_file_path}'."
        )

    # 3. Exact bare symbol_name within the SAME file (only if unique in that file)
    req_name = (item.metadata or {}).get("requested_symbol_name")
    if isinstance(req_name, str) and req_name.strip():
        same_file = [n for n in symbol_nodes if n.name == req_name.strip()]
        if len(same_file) == 1:
            return same_file, None
        if len(same_file) > 1:
            return [], (
                f"Symbol name '{req_name}' is ambiguous within '{item.new_file_path}' "
                f"({len(same_file)} matches); provide qualified_symbol_name or symbol_id."
            )
        return [], f"Symbol '{req_name}' was not found in '{item.new_file_path}'."

    # 4. Line-range overlap within the file
    if item.new_start_line is not None:
        end_line = item.new_end_line or item.new_start_line
        overlapping = [
            n
            for n in symbol_nodes
            if n.start_line is not None
            and n.end_line is not None
            and n.start_line <= end_line
            and n.end_line >= item.new_start_line
        ]
        if overlapping:
            return overlapping, None

    # 5. File-level seed fallback (for whole-file changes or files without symbol overlap)
    if file_nodes:
        return file_nodes, None

    return [], f"Could not resolve file node for '{item.new_file_path}'."


def resolve_change_set_seeds(
    db: Session,
    *,
    change_set: ChangeSet,
    target_graph_version_id: UUID,
    base_graph_version_id: UUID | None = None,
) -> SeedResolutionResult:
    """Resolve all normalized ChangeSetItems into deduplicated GraphNode seeds."""
    result = SeedResolutionResult()
    paths: set[str] = set()
    for item in change_set.changes:
        if item.new_file_path:
            paths.add(item.new_file_path)
        if item.old_file_path:
            paths.add(item.old_file_path)

    target_nodes = _load_nodes_for_paths(
        db,
        repository_id=change_set.repository_id,
        workspace_id=change_set.workspace_id,
        graph_version_id=target_graph_version_id,
        file_paths=paths,
    )
    target_by_path: dict[str, list[GraphNode]] = {}
    for node in target_nodes:
        if node.file_path:
            target_by_path.setdefault(node.file_path, []).append(node)

    base_by_path: dict[str, list[GraphNode]] = {}
    if base_graph_version_id is not None:
        base_nodes = _load_nodes_for_paths(
            db,
            repository_id=change_set.repository_id,
            workspace_id=change_set.workspace_id,
            graph_version_id=base_graph_version_id,
            file_paths=paths,
        )
        for node in base_nodes:
            if node.file_path:
                base_by_path.setdefault(node.file_path, []).append(node)

    seen_seed_keys: set[tuple[str, UUID]] = set()

    for item in change_set.changes:
        prefer_base = item.change_type == ChangeType.DELETED and base_graph_version_id is not None
        if prefer_base and base_graph_version_id is not None:
            lookup_path = item.old_file_path or item.new_file_path
            matched, err = _match_change_in_nodes(item, base_by_path.get(lookup_path, []))
            if matched:
                for node in matched:
                    key = (node.node_id, base_graph_version_id)
                    if key not in seen_seed_keys:
                        seen_seed_keys.add(key)
                        result.seeds.append(
                            ResolvedSeed(
                                node=node,
                                change_item=item,
                                graph_version_id=base_graph_version_id,
                                resolution_source="base_graph",
                            )
                        )
                continue

        target_lookup = item.new_file_path or item.old_file_path or ""
        matched, err = _match_change_in_nodes(item, target_by_path.get(target_lookup, []))
        if matched:
            for node in matched:
                key = (node.node_id, target_graph_version_id)
                if key not in seen_seed_keys:
                    seen_seed_keys.add(key)
                    result.seeds.append(
                        ResolvedSeed(
                            node=node,
                            change_item=item,
                            graph_version_id=target_graph_version_id,
                            resolution_source="target_graph",
                        )
                    )
            continue

        # Fallback to base_graph for renamed/deleted items not present in target_graph
        if base_graph_version_id is not None:
            lookup_path = item.old_file_path or item.new_file_path
            base_matched, _ = _match_change_in_nodes(item, base_by_path.get(lookup_path, []))
            if base_matched:
                for node in base_matched:
                    key = (node.node_id, base_graph_version_id)
                    if key not in seen_seed_keys:
                        seen_seed_keys.add(key)
                        result.seeds.append(
                            ResolvedSeed(
                                node=node,
                                change_item=item,
                                graph_version_id=base_graph_version_id,
                                resolution_source="base_graph",
                            )
                        )
                continue

        reason = err or f"Unresolved change for '{item.new_file_path}'."
        result.unresolved.append(UnresolvedChange(change_item=item, reason=reason))
        result.warnings.append(reason)

    return result
