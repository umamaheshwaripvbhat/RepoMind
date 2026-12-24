"""Static API endpoint and public-interface discovery for Stage 7 Change-Impact Analysis.

Honesty invariants:
- Detects only statically verifiable route declarations (FastAPI decorators, Express
  route registrations) and explicitly exported TypeScript/JavaScript symbols/interfaces.
- NEVER invents HTTP methods or route paths.
- Clearly reports when framework routing cannot be statically resolved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from app.models.graph import GraphNode, GraphNodeType
from app.models.impact import PublicInterfaceChangeType
from app.models.repository import Repository
from app.schemas.impact import RelationshipHop
from app.services.impact.impact_traversal import ReverseImpactResult

_FASTAPI_ROUTE_RE = re.compile(
    r"""^\s*@(?:[A-Za-z_][A-Za-z0-9_]*)\.(get|post|put|patch|delete|options|head|api_route)\s*\(\s*(?:path\s*=\s*)?["']([^"']+)["']""",
    re.IGNORECASE,
)
_PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")

_EXPRESS_ROUTE_RE = re.compile(
    r"""\b(?:app|router)\.(get|post|put|patch|delete|all)\s*\(\s*["'`]([^"'`]+)["'`]""",
    re.IGNORECASE,
)
_TS_EXPORT_RE = re.compile(
    r"""^\s*export\s+(?:default\s+)?(?:async\s+)?(function|class|interface|type|const)\s+([A-Za-z_$][A-Za-z0-9_$]*)"""
)


@dataclass(slots=True)
class DiscoveredApiEndpoint:
    affected_node_id: str | None
    http_method: str | None
    route_path: str | None
    interface_change_type: PublicInterfaceChangeType
    source_file_id: UUID | None
    source_file_path: str
    start_line: int | None
    end_line: int | None
    related_symbol: str | None
    confidence: float
    relationship_path: list[RelationshipHop]
    evidence: dict[str, object]


def _read_sanitized_file_lines(repository: Repository, file_path: str) -> list[str] | None:
    if not repository.storage_path:
        return None
    sanitized_root = Path(repository.storage_path) / "sanitized"
    target = (sanitized_root / file_path).resolve()
    try:
        target.relative_to(sanitized_root.resolve())
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _scan_fastapi_routes(
    lines: list[str],
    *,
    file_path: str,
    file_id: UUID | None,
    candidate_nodes: list[tuple[GraphNode, bool, list[RelationshipHop], float]],
    graph_version_key: str,
) -> list[DiscoveredApiEndpoint]:
    found: list[DiscoveredApiEndpoint] = []
    nodes_by_name = {n.name: (n, is_seed, path, conf) for n, is_seed, path, conf in candidate_nodes}
    file_level_match = next(
        (
            (n, is_seed, path, conf)
            for n, is_seed, path, conf in candidate_nodes
            if n.node_type == GraphNodeType.FILE.value
        ),
        None,
    )

    for idx, line in enumerate(lines):
        m = _FASTAPI_ROUTE_RE.match(line)
        if not m:
            continue
        method = m.group(1).upper()
        if method == "API_ROUTE":
            method = "ANY"
        route_path = m.group(2)

        # Look ahead up to 12 lines for the handler `def`
        handler_name: str | None = None
        def_line_idx = idx
        for offset in range(1, min(13, len(lines) - idx)):
            dm = _PY_DEF_RE.match(lines[idx + offset])
            if dm:
                handler_name = dm.group(1)
                def_line_idx = idx + offset
                break

        matched = nodes_by_name.get(handler_name) if handler_name else None
        if matched is None and file_level_match is not None:
            matched = file_level_match
        if matched is None:
            continue

        node, is_seed, rel_path, conf = matched
        change_type = (
            PublicInterfaceChangeType.PUBLIC_API_CHANGE
            if is_seed
            else PublicInterfaceChangeType.DEPENDENCY_ONLY_CHANGE
        )
        found.append(
            DiscoveredApiEndpoint(
                affected_node_id=node.node_id,
                http_method=method,
                route_path=route_path,
                interface_change_type=change_type,
                source_file_id=file_id,
                source_file_path=file_path,
                start_line=idx + 1,
                end_line=node.end_line or (def_line_idx + 1),
                related_symbol=handler_name or node.name,
                confidence=round(min(0.95, max(0.5, conf)), 4),
                relationship_path=rel_path,
                evidence={
                    "graph_version": graph_version_key,
                    "source_file_path": file_path,
                    "source_line": idx + 1,
                    "resolution_methods": ["static_fastapi_decorator"],
                    "path_count": 1,
                    "is_public_interface": True,
                    "snippet_preview": line.strip()[:160],
                    "extra": {"framework": "fastapi"},
                },
            )
        )
    return found


def _scan_express_and_ts_exports(
    lines: list[str],
    *,
    file_path: str,
    file_id: UUID | None,
    candidate_nodes: list[tuple[GraphNode, bool, list[RelationshipHop], float]],
    graph_version_key: str,
) -> list[DiscoveredApiEndpoint]:
    found: list[DiscoveredApiEndpoint] = []
    nodes_by_name = {n.name: (n, is_seed, path, conf) for n, is_seed, path, conf in candidate_nodes}
    primary = candidate_nodes[0] if candidate_nodes else None

    for idx, line in enumerate(lines):
        em = _EXPRESS_ROUTE_RE.search(line)
        if em and primary is not None:
            node, is_seed, rel_path, conf = primary
            method = em.group(1).upper()
            route_path = em.group(2)
            found.append(
                DiscoveredApiEndpoint(
                    affected_node_id=node.node_id,
                    http_method=method,
                    route_path=route_path,
                    interface_change_type=(
                        PublicInterfaceChangeType.PUBLIC_API_CHANGE
                        if is_seed
                        else PublicInterfaceChangeType.DEPENDENCY_ONLY_CHANGE
                    ),
                    source_file_id=file_id,
                    source_file_path=file_path,
                    start_line=idx + 1,
                    end_line=idx + 1,
                    related_symbol=node.name,
                    confidence=round(min(0.9, max(0.5, conf)), 4),
                    relationship_path=rel_path,
                    evidence={
                        "graph_version": graph_version_key,
                        "source_file_path": file_path,
                        "source_line": idx + 1,
                        "resolution_methods": ["static_express_route"],
                        "path_count": 1,
                        "is_public_interface": True,
                        "snippet_preview": line.strip()[:160],
                        "extra": {"framework": "express"},
                    },
                )
            )
            continue

        tm = _TS_EXPORT_RE.match(line)
        if tm:
            kind = tm.group(1)
            sym_name = tm.group(2)
            matched = nodes_by_name.get(sym_name)
            if matched is None:
                continue
            node, is_seed, rel_path, conf = matched
            found.append(
                DiscoveredApiEndpoint(
                    affected_node_id=node.node_id,
                    http_method=None,
                    route_path=None,
                    interface_change_type=(
                        PublicInterfaceChangeType.EXPORTED_INTERFACE_CHANGE
                        if is_seed
                        else PublicInterfaceChangeType.DEPENDENCY_ONLY_CHANGE
                    ),
                    source_file_id=file_id,
                    source_file_path=file_path,
                    start_line=idx + 1,
                    end_line=node.end_line or (idx + 1),
                    related_symbol=sym_name,
                    confidence=round(min(0.92, max(0.5, conf)), 4),
                    relationship_path=rel_path,
                    evidence={
                        "graph_version": graph_version_key,
                        "source_file_path": file_path,
                        "source_line": idx + 1,
                        "resolution_methods": ["static_ts_export"],
                        "path_count": 1,
                        "is_public_interface": True,
                        "snippet_preview": line.strip()[:160],
                        "extra": {"export_kind": kind},
                    },
                )
            )
    return found


def discover_affected_apis(
    *,
    repository: Repository,
    graph_version_key: str,
    traversal: ReverseImpactResult,
) -> tuple[list[DiscoveredApiEndpoint], str | None]:
    """Statically discover affected FastAPI/Express routes and exported public interfaces."""
    by_file: dict[str, list[tuple[GraphNode, bool, list[RelationshipHop], float]]] = {}

    for node in traversal.seed_nodes.values():
        if node.file_path:
            by_file.setdefault(node.file_path, []).append((node, True, [], 1.0))

    for rec in traversal.impacted.values():
        if rec.node.file_path:
            by_file.setdefault(rec.node.file_path, []).append(
                (rec.node, False, rec.shortest_path, rec.path_confidence)
            )

    discovered: list[DiscoveredApiEndpoint] = []
    seen_keys: set[tuple[str, str | None, str | None, str | None]] = set()

    for file_path in sorted(by_file.keys()):
        entries = by_file[file_path]
        file_id = next((n.file_id for n, _, _, _ in entries if n.file_id is not None), None)
        lines = _read_sanitized_file_lines(repository, file_path)
        if not lines:
            continue

        if file_path.endswith(".py"):
            hits = _scan_fastapi_routes(
                lines,
                file_path=file_path,
                file_id=file_id,
                candidate_nodes=entries,
                graph_version_key=graph_version_key,
            )
        elif file_path.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
            hits = _scan_express_and_ts_exports(
                lines,
                file_path=file_path,
                file_id=file_id,
                candidate_nodes=entries,
                graph_version_key=graph_version_key,
            )
        else:
            hits = []

        for item in hits:
            key = (
                item.source_file_path,
                item.http_method,
                item.route_path,
                item.related_symbol,
            )
            if key not in seen_keys:
                seen_keys.add(key)
                discovered.append(item)

    discovery_note = (
        "Static endpoint discovery inspects FastAPI decorators, Express route registrations, "
        "and exported JS/TS interfaces. Dynamic or reflection-registered routes cannot be "
        "detected statically."
    )
    return discovered[:50], discovery_note
