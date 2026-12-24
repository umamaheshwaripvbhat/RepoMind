"""NetworkX MultiDiGraph construction engine from Stage 3 parsed AST records.

Constructs a deterministic, cycle-safe, typed `networkx.MultiDiGraph` containing:
- Nodes: repository, module, file, class, function, method, interface, type
- Edges: CONTAINS, DEFINES, IMPORTS, EXPORTS, CALLS, INHERITS, REFERENCES

Reuses Stage 3 `RepositoryFile`, `CodeSymbol`, `FileImport`, and `SymbolRelationship`
records plus Tree-sitter static call/reference/export extraction (never executes user code).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any

import networkx as nx

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod
from app.models.parsing import CodeSymbol, FileImport, SymbolRelationship
from app.models.repository import Repository, RepositoryFile
from app.services.graph.graph_parser import extract_static_signals_from_disk
from app.services.graph.graph_resolver import StaticRelationshipResolver
from app.services.graph.graph_types import (
    BuiltEdge,
    BuiltGraphResult,
    BuiltNode,
    FileStaticSignals,
    make_edge_id,
    make_node_id,
)

_SYMBOL_TYPE_MAP: dict[str, GraphNodeType] = {
    "class": GraphNodeType.CLASS,
    "function": GraphNodeType.FUNCTION,
    "method": GraphNodeType.METHOD,
    "interface": GraphNodeType.INTERFACE,
    "type": GraphNodeType.TYPE,
    "enum": GraphNodeType.TYPE,
    "module": GraphNodeType.MODULE,
}


def build_repository_multidigraph(
    *,
    repository: Repository,
    source_revision: str,
    files: list[RepositoryFile],
    symbols: list[CodeSymbol],
    imports: list[FileImport],
    relationships: list[SymbolRelationship],
    source_overrides: dict[str, str] | None = None,
) -> BuiltGraphResult:
    """Build and validate a `networkx.MultiDiGraph` for a parsed repository revision."""
    nodes: dict[str, BuiltNode] = {}
    edges: dict[str, BuiltEdge] = {}

    def _add_node(node: BuiltNode) -> BuiltNode:
        if node.node_id not in nodes:
            nodes[node.node_id] = node
        return nodes[node.node_id]

    def _add_structural_edge(
        *,
        source_node_id: str,
        target_node_id: str,
        relation_type: GraphRelationshipType,
        source_file_path: str | None = None,
        source_line: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if source_node_id == target_node_id:
            return
        edge_id = make_edge_id(
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            relation_type=relation_type,
            source_file_path=source_file_path,
            source_line=source_line,
        )
        if edge_id not in edges:
            edges[edge_id] = BuiltEdge(
                edge_id=edge_id,
                source_node_id=source_node_id,
                target_node_id=target_node_id,
                relation_type=relation_type,
                confidence=1.0,
                resolution_method=GraphResolutionMethod.AST_STRUCTURAL,
                source_file_path=source_file_path,
                source_line=source_line,
                metadata=metadata or {},
            )

    # 1. Root Repository Node
    repo_node = _add_node(
        BuiltNode(
            node_id=make_node_id(
                repository_id=repository.id,
                source_revision=source_revision,
                node_type=GraphNodeType.REPOSITORY,
                qualified_name=f"repo:{repository.id}",
            ),
            node_type=GraphNodeType.REPOSITORY,
            name=repository.name,
            qualified_name=repository.name,
            commit_sha=source_revision,
            metadata={
                "branch": repository.branch,
                "source_type": repository.source_type,
                "source_revision": source_revision,
            },
        )
    )

    # 2. Module (directory/package) and File Nodes (strictly skipping secret-excluded files!)
    active_files = [f for f in files if not f.is_excluded]
    file_nodes_by_path: dict[str, BuiltNode] = {}
    file_nodes_by_db_id: dict[str, BuiltNode] = {}
    module_nodes_by_name: dict[str, BuiltNode] = {}

    for rf in sorted(active_files, key=lambda x: x.file_path):
        posix = PurePosixPath(rf.file_path)
        parent_dir = str(posix.parent)

        parent_container_id = repo_node.node_id
        if parent_dir and parent_dir != ".":
            mod_qualified = parent_dir.replace("/", ".")
            mod_name = posix.parent.name
            mod_node_id = make_node_id(
                repository_id=repository.id,
                source_revision=source_revision,
                node_type=GraphNodeType.MODULE,
                qualified_name=mod_qualified,
            )
            mod_node = _add_node(
                BuiltNode(
                    node_id=mod_node_id,
                    node_type=GraphNodeType.MODULE,
                    name=mod_name,
                    qualified_name=mod_qualified,
                    file_path=parent_dir,
                    language=rf.language,
                    commit_sha=source_revision,
                    metadata={"directory_path": parent_dir},
                )
            )
            module_nodes_by_name[mod_qualified] = mod_node
            _add_structural_edge(
                source_node_id=repo_node.node_id,
                target_node_id=mod_node.node_id,
                relation_type=GraphRelationshipType.CONTAINS,
                metadata={"structural": "repo_module"},
            )
            parent_container_id = mod_node.node_id

        fnode = _add_node(
            BuiltNode(
                node_id=make_node_id(
                    repository_id=repository.id,
                    source_revision=source_revision,
                    node_type=GraphNodeType.FILE,
                    qualified_name=rf.file_path,
                ),
                node_type=GraphNodeType.FILE,
                name=posix.name,
                qualified_name=rf.file_path,
                file_id=rf.id,
                file_path=rf.file_path,
                language=rf.language,
                start_line=1,
                end_line=max(1, rf.line_count),
                commit_sha=source_revision,
                parser_type=rf.parser_type,
                metadata={
                    "parse_status": rf.parse_status,
                    "parse_error": rf.parse_error,
                    "line_count": rf.line_count,
                    "byte_size": rf.byte_size,
                    "symbol_count": rf.symbol_count,
                    "chunk_count": rf.chunk_count,
                    "secrets_redacted_count": rf.secrets_redacted_count,
                },
            )
        )
        file_nodes_by_path[rf.file_path] = fnode
        file_nodes_by_db_id[str(rf.id)] = fnode
        _add_structural_edge(
            source_node_id=parent_container_id,
            target_node_id=fnode.node_id,
            relation_type=GraphRelationshipType.CONTAINS,
            source_file_path=rf.file_path,
            source_line=1,
        )

    # 3. Symbol Nodes (class, function, method, interface, type) with nested hierarchy
    symbols_by_db_id: dict[str, CodeSymbol] = {str(s.id): s for s in symbols}
    symbol_nodes_by_db_id: dict[str, BuiltNode] = {}
    symbols_by_file: dict[str, list[BuiltNode]] = defaultdict(list)

    # Order parents before children by start_line so parent metadata is always available
    ordered_symbols = sorted(
        symbols,
        key=lambda s: (s.file_path, s.parent_symbol_id is not None, s.start_line, s.start_column),
    )
    for sym in ordered_symbols:
        fnode = file_nodes_by_db_id.get(str(sym.file_id)) or file_nodes_by_path.get(sym.file_path)
        if fnode is None:
            continue

        mapped_type = _SYMBOL_TYPE_MAP.get(sym.symbol_type)
        if mapped_type is None:
            continue

        # Rule: a function nested inside a class MUST be represented as a method
        parent_sym = (
            symbols_by_db_id.get(str(sym.parent_symbol_id)) if sym.parent_symbol_id else None
        )
        if mapped_type == GraphNodeType.FUNCTION and parent_sym is not None:
            if parent_sym.symbol_type == "class":
                mapped_type = GraphNodeType.METHOD

        qualified_key = f"{sym.file_path}::{sym.qualified_name}"
        if (
            make_node_id(
                repository_id=repository.id,
                source_revision=source_revision,
                node_type=mapped_type,
                qualified_name=qualified_key,
            )
            in nodes
        ):
            # Disambiguate overloads / duplicate definitions in the same file deterministically
            qualified_key = f"{sym.file_path}::{sym.qualified_name}@L{sym.start_line}"

        snode = _add_node(
            BuiltNode(
                node_id=make_node_id(
                    repository_id=repository.id,
                    source_revision=source_revision,
                    node_type=mapped_type,
                    qualified_name=qualified_key,
                ),
                node_type=mapped_type,
                name=sym.symbol_name,
                qualified_name=sym.qualified_name,
                file_id=sym.file_id,
                symbol_id=sym.id,
                file_path=sym.file_path,
                language=sym.language,
                start_line=sym.start_line,
                end_line=sym.end_line,
                start_column=sym.start_column,
                end_column=sym.end_column,
                commit_sha=source_revision,
                parser_type=fnode.parser_type,
                metadata={
                    "signature": sym.signature,
                    "parameters": list(sym.parameters or []),
                    "is_exported": bool(sym.is_exported),
                    "content_hash": sym.content_hash,
                },
            )
        )
        symbol_nodes_by_db_id[str(sym.id)] = snode
        symbols_by_file[sym.file_path].append(snode)

    # 4. Structural CONTAINS & DEFINES edges
    for sym in ordered_symbols:
        snode = symbol_nodes_by_db_id.get(str(sym.id))
        fnode = file_nodes_by_db_id.get(str(sym.file_id)) or file_nodes_by_path.get(sym.file_path)
        if snode is None or fnode is None:
            continue

        parent_node = (
            symbol_nodes_by_db_id.get(str(sym.parent_symbol_id))
            if sym.parent_symbol_id
            else None
        )
        if parent_node is not None:
            snode.metadata["parent_node_id"] = parent_node.node_id
            _add_structural_edge(
                source_node_id=parent_node.node_id,
                target_node_id=snode.node_id,
                relation_type=GraphRelationshipType.CONTAINS,
                source_file_path=sym.file_path,
                source_line=sym.start_line,
            )
            _add_structural_edge(
                source_node_id=parent_node.node_id,
                target_node_id=snode.node_id,
                relation_type=GraphRelationshipType.DEFINES,
                source_file_path=sym.file_path,
                source_line=sym.start_line,
            )
        else:
            _add_structural_edge(
                source_node_id=fnode.node_id,
                target_node_id=snode.node_id,
                relation_type=GraphRelationshipType.CONTAINS,
                source_file_path=sym.file_path,
                source_line=sym.start_line,
            )
            _add_structural_edge(
                source_node_id=fnode.node_id,
                target_node_id=snode.node_id,
                relation_type=GraphRelationshipType.DEFINES,
                source_file_path=sym.file_path,
                source_line=sym.start_line,
            )

    # 5. Extract Tree-sitter static call/reference/export signals for non-excluded AST files
    signals_by_file: dict[str, FileStaticSignals] = {}
    storage_base: str | None = None
    if repository.storage_path:
        from pathlib import Path

        sanitized_dir = Path(repository.storage_path) / "sanitized"
        storage_base = str(
            sanitized_dir if sanitized_dir.is_dir() else Path(repository.storage_path)
        )

    for rf in active_files:
        if source_overrides and rf.file_path in source_overrides:
            from app.services.graph.graph_parser import extract_static_signals_from_source

            signals_by_file[rf.file_path] = extract_static_signals_from_source(
                rf.file_path, source_overrides[rf.file_path]
            )
        elif storage_base:
            signals_by_file[rf.file_path] = extract_static_signals_from_disk(
                storage_base, rf.file_path
            )

    # 6. Resolve IMPORTS, EXPORTS, INHERITS, CALLS, REFERENCES
    imports_by_file: dict[str, list[FileImport]] = defaultdict(list)
    for imp in imports:
        fnode = file_nodes_by_db_id.get(str(imp.file_id))
        if fnode and fnode.file_path:
            imports_by_file[fnode.file_path].append(imp)

    resolver = StaticRelationshipResolver(
        nodes=nodes,
        file_nodes_by_path=file_nodes_by_path,
        module_nodes_by_name=module_nodes_by_name,
        symbol_nodes_by_db_id=symbol_nodes_by_db_id,
        symbols_by_file=symbols_by_file,
    )
    resolver.resolve_imports(imports_by_file)
    resolver.resolve_exports(signals_by_file)
    resolver.resolve_inheritance(relationships)
    resolver.resolve_calls_and_references(signals_by_file)

    for eid, edge in resolver.edges.items():
        if eid not in edges:
            edges[eid] = edge

    # 7. Assemble & validate NetworkX MultiDiGraph
    g = nx.MultiDiGraph()
    for nid, n in nodes.items():
        g.add_node(
            nid,
            node_type=n.node_type.value,
            name=n.name,
            qualified_name=n.qualified_name,
            file_path=n.file_path,
            language=n.language,
        )

    valid_edges: dict[str, BuiltEdge] = {}
    for eid, e in edges.items():
        if e.source_node_id in nodes and e.target_node_id in nodes:
            g.add_edge(
                e.source_node_id,
                e.target_node_id,
                key=eid,
                relation_type=e.relation_type.value,
                confidence=e.confidence,
                resolution_method=e.resolution_method.value,
                source_file_path=e.source_file_path,
                source_line=e.source_line,
            )
            valid_edges[eid] = e

    return BuiltGraphResult(
        graph=g,
        nodes=nodes,
        edges=valid_edges,
        unresolved_count=resolver.unresolved_count,
        unresolved_samples=resolver.unresolved_samples,
    )
