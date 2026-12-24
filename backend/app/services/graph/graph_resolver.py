"""Static relationship resolution for IMPORTS, EXPORTS, INHERITS, CALLS, and REFERENCES.

Static Analysis Honesty Invariants:
- Never executes repository code or claims dynamic runtime dispatch is statically proven.
- Records explicit `resolution_method` and calibrated `confidence` on every edge.
- Leaves ambiguous or external targets unresolved (incrementing `unresolved_count`)
  rather than fabricating false relationships.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod
from app.models.parsing import FileImport, SymbolRelationship
from app.services.graph.graph_types import (
    BuiltEdge,
    BuiltNode,
    FileStaticSignals,
    make_edge_id,
)

_CODE_EXTENSIONS = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")


class StaticRelationshipResolver:
    """Resolves internal imports, exports, inheritance, calls, and symbol references."""

    def __init__(
        self,
        *,
        nodes: dict[str, BuiltNode],
        file_nodes_by_path: dict[str, BuiltNode],
        module_nodes_by_name: dict[str, BuiltNode],
        symbol_nodes_by_db_id: dict[str, BuiltNode],
        symbols_by_file: dict[str, list[BuiltNode]],
    ) -> None:
        self.nodes = nodes
        self.file_nodes_by_path = file_nodes_by_path
        self.module_nodes_by_name = module_nodes_by_name
        self.symbol_nodes_by_db_id = symbol_nodes_by_db_id
        self.symbols_by_file = symbols_by_file

        # Lookup indexes for deterministic resolution
        self.symbols_by_name: dict[str, list[BuiltNode]] = defaultdict(list)
        self.symbols_by_file_and_name: dict[tuple[str, str], list[BuiltNode]] = defaultdict(list)
        self.methods_by_class_id: dict[str, dict[str, BuiltNode]] = defaultdict(dict)
        self.module_path_to_file: dict[str, BuiltNode] = {}
        self._build_lookup_tables()

        # Per-file resolved import symbol bindings: file_path -> {local_alias: target_node_id}
        self.imported_symbols_by_file: dict[str, dict[str, str]] = defaultdict(dict)
        self.imported_files_by_file: dict[str, dict[str, str]] = defaultdict(dict)
        # Resolved class base edges for method-inheritance lookups: class_node_id -> [base_node_ids]
        self.class_bases: dict[str, list[str]] = defaultdict(list)

        self.edges: dict[str, BuiltEdge] = {}
        self.unresolved_count: int = 0
        self.unresolved_samples: list[dict[str, Any]] = []

    def _build_lookup_tables(self) -> None:
        # Prioritize production source packages (e.g., src/, app/, __init__.py) over tests/examples
        # so absolute imports like `from flask import Flask` resolve to `src/flask/__init__.py`
        # instead of nested test fixtures.
        def _path_priority(fp: str) -> tuple[int, int, int, str]:
            lower = fp.lower()
            parts = lower.split("/")
            is_test_or_example = int(
                any(
                    p in ("test", "tests", "example", "examples", "docs", "fixtures")
                    for p in parts
                )
            )
            is_pkg_init = 0 if PurePosixPath(fp).stem in ("__init__", "index") else 1
            return (is_test_or_example, is_pkg_init, len(parts), fp)

        for file_path, fnode in sorted(
            self.file_nodes_by_path.items(), key=lambda kv: _path_priority(kv[0])
        ):
            posix = PurePosixPath(file_path)
            no_ext = str(posix.with_suffix(""))
            dotted = no_ext.replace("/", ".")
            self.module_path_to_file.setdefault(dotted, fnode)
            if posix.stem == "__init__" or posix.stem == "index":
                parent_parts = [p for p in str(posix.parent).split("/") if p and p != "."]
                for idx in range(len(parent_parts)):
                    parent_dotted = ".".join(parent_parts[idx:])
                    if parent_dotted:
                        self.module_path_to_file.setdefault(parent_dotted, fnode)
            # Also register suffix-stripped paths (e.g. backend/app/foo.py -> app.foo)
            parts = no_ext.split("/")
            for idx in range(1, len(parts)):
                suffix_dotted = ".".join(parts[idx:])
                self.module_path_to_file.setdefault(suffix_dotted, fnode)

        for node in self.nodes.values():
            if node.node_type in (
                GraphNodeType.CLASS,
                GraphNodeType.FUNCTION,
                GraphNodeType.METHOD,
                GraphNodeType.INTERFACE,
                GraphNodeType.TYPE,
            ):
                self.symbols_by_name[node.name].append(node)
                if node.file_path:
                    self.symbols_by_file_and_name[(node.file_path, node.name)].append(node)
            if node.node_type == GraphNodeType.METHOD:
                parent_node_id = node.metadata.get("parent_node_id")
                if isinstance(parent_node_id, str):
                    self.methods_by_class_id[parent_node_id][node.name] = node

    def _add_edge(
        self,
        *,
        source_node_id: str,
        target_node_id: str,
        relation_type: GraphRelationshipType,
        confidence: float,
        resolution_method: GraphResolutionMethod,
        source_file_path: str | None,
        source_line: int | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if source_node_id == target_node_id:
            return
        if source_node_id not in self.nodes or target_node_id not in self.nodes:
            return
        edge_id = make_edge_id(
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            relation_type=relation_type,
            source_file_path=source_file_path,
            source_line=source_line,
        )
        existing = self.edges.get(edge_id)
        if existing is not None and existing.confidence >= confidence:
            return
        self.edges[edge_id] = BuiltEdge(
            edge_id=edge_id,
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            relation_type=relation_type,
            confidence=round(max(0.0, min(1.0, confidence)), 3),
            resolution_method=resolution_method,
            source_file_path=source_file_path,
            source_line=source_line,
            metadata=metadata or {},
        )

    def _record_unresolved(
        self,
        *,
        relation_type: str,
        source_file_path: str,
        line: int | None,
        target: str,
        reason: str,
    ) -> None:
        self.unresolved_count += 1
        if len(self.unresolved_samples) < 50:
            self.unresolved_samples.append(
                {
                    "relation_type": relation_type,
                    "source_file_path": source_file_path,
                    "source_line": line,
                    "target": target,
                    "reason": reason,
                }
            )

    def resolve_import_target_file(
        self, *, importing_file_path: str, source_module: str, is_relative: bool
    ) -> BuiltNode | None:
        """Resolve Python or JS/TS relative/internal import specifier to an internal file node."""
        spec = source_module.strip()
        if not spec:
            return None

        importing_dir = PurePosixPath(importing_file_path).parent

        # 1. JS/TS relative imports (./foo, ../bar/baz) or tsconfig @/ alias
        if spec.startswith("./") or spec.startswith("../") or spec.startswith("@/"):
            if spec.startswith("@/"):
                rel = spec[2:]
                candidates_base = [
                    PurePosixPath("src") / rel,
                    PurePosixPath("frontend/src") / rel,
                    PurePosixPath(rel),
                ]
            else:
                candidates_base = [PurePosixPath(_norm_posix(importing_dir / spec))]

            for base in candidates_base:
                found = self._match_path_candidates(str(base))
                if found is not None:
                    return found
            return None

        # 2. Python relative imports (.auth, ..core.security, .)
        if is_relative or spec.startswith("."):
            dots = len(spec) - len(spec.lstrip("."))
            remainder = spec.lstrip(".")
            parent = importing_dir
            for _ in range(max(0, dots - 1)):
                parent = parent.parent
            if remainder:
                base = parent / remainder.replace(".", "/")
            else:
                base = parent
            found = self._match_path_candidates(_norm_posix(base))
            if found is not None:
                return found
            return None

        # 3. Internal Python dotted import or internal path import (e.g. app.services.auth)
        normalized_dotted = spec.replace("/", ".")
        if normalized_dotted in self.module_path_to_file:
            return self.module_path_to_file[normalized_dotted]

        slash_path = spec.replace(".", "/")
        found = self._match_path_candidates(slash_path)
        if found is not None:
            return found
        return None

    def _match_path_candidates(self, base_path: str) -> BuiltNode | None:
        cleaned = base_path.lstrip("./")
        if cleaned in self.file_nodes_by_path:
            return self.file_nodes_by_path[cleaned]
        # TypeScript ESM NodeNext: `import ... from './foo.js'` resolves to `./foo.ts` / `.tsx`
        for js_ext in (".js", ".jsx", ".mjs", ".cjs"):
            if cleaned.endswith(js_ext):
                stem = cleaned[: -len(js_ext)]
                for ts_ext in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx"):
                    cand = f"{stem}{ts_ext}"
                    if cand in self.file_nodes_by_path:
                        return self.file_nodes_by_path[cand]
        for ext in _CODE_EXTENSIONS:
            cand = f"{cleaned}{ext}"
            if cand in self.file_nodes_by_path:
                return self.file_nodes_by_path[cand]
        for index_name in ("__init__.py", "index.ts", "index.tsx", "index.js", "index.jsx"):
            cand = f"{cleaned}/{index_name}" if cleaned else index_name
            if cand in self.file_nodes_by_path:
                return self.file_nodes_by_path[cand]
        return None

    def resolve_imports(self, imports_by_file: dict[str, list[FileImport]]) -> None:
        """Resolve FileImport records into IMPORTS edges (file->file and file->symbol)."""
        for file_path, imp_rows in imports_by_file.items():
            src_file = self.file_nodes_by_path.get(file_path)
            if src_file is None:
                continue

            for imp in imp_rows:
                target_file = self.resolve_import_target_file(
                    importing_file_path=file_path,
                    source_module=imp.source_module,
                    is_relative=imp.is_relative,
                )
                if target_file is None:
                    # Also handle `from pkg import submodule` where pkg resolves to dir/submodule.py
                    resolved_any_sub = False
                    for imported_name in imp.imported_names or []:
                        if imported_name == "*":
                            continue
                        sub_spec = (
                            f"{imp.source_module}.{imported_name}"
                            if imp.source_module != "."
                            else f".{imported_name}"
                        )
                        sub_file = self.resolve_import_target_file(
                            importing_file_path=file_path,
                            source_module=sub_spec,
                            is_relative=imp.is_relative or sub_spec.startswith("."),
                        )
                        if sub_file is not None:
                            resolved_any_sub = True
                            self.imported_files_by_file[file_path][imported_name] = (
                                sub_file.node_id
                            )
                            self._add_edge(
                                source_node_id=src_file.node_id,
                                target_node_id=sub_file.node_id,
                                relation_type=GraphRelationshipType.IMPORTS,
                                confidence=0.95,
                                resolution_method=GraphResolutionMethod.STATIC_IMPORT_RESOLVED,
                                source_file_path=file_path,
                                source_line=imp.line_number,
                                metadata={
                                    "source_module": imp.source_module,
                                    "imported_name": imported_name,
                                    "import_kind": imp.import_kind,
                                },
                            )
                    if not resolved_any_sub:
                        self._record_unresolved(
                            relation_type=GraphRelationshipType.IMPORTS.value,
                            source_file_path=file_path,
                            line=imp.line_number,
                            target=imp.source_module,
                            reason="external_or_unindexed_module",
                        )
                    continue

                # File-to-file IMPORTS edge
                self._add_edge(
                    source_node_id=src_file.node_id,
                    target_node_id=target_file.node_id,
                    relation_type=GraphRelationshipType.IMPORTS,
                    confidence=0.95,
                    resolution_method=GraphResolutionMethod.STATIC_IMPORT_RESOLVED,
                    source_file_path=file_path,
                    source_line=imp.line_number,
                    metadata={
                        "source_module": imp.source_module,
                        "imported_names": list(imp.imported_names or []),
                        "import_kind": imp.import_kind,
                    },
                )
                alias_key = imp.alias or PurePosixPath(target_file.file_path or "").stem
                if alias_key:
                    self.imported_files_by_file[file_path][alias_key] = target_file.node_id

                # Bind named imported symbols (e.g. `from auth import verify_jwt`)
                for imported_name in imp.imported_names or []:
                    if imported_name == "*":
                        continue
                    matches = self.symbols_by_file_and_name.get(
                        (target_file.file_path or "", imported_name), []
                    )
                    if matches:
                        target_sym = matches[0]
                        self.imported_symbols_by_file[file_path][imported_name] = (
                            target_sym.node_id
                        )
                        self._add_edge(
                            source_node_id=src_file.node_id,
                            target_node_id=target_sym.node_id,
                            relation_type=GraphRelationshipType.IMPORTS,
                            confidence=0.95,
                            resolution_method=GraphResolutionMethod.STATIC_IMPORT_RESOLVED,
                            source_file_path=file_path,
                            source_line=imp.line_number,
                            metadata={
                                "source_module": imp.source_module,
                                "imported_name": imported_name,
                            },
                        )

    def resolve_exports(self, signals_by_file: dict[str, FileStaticSignals]) -> None:
        """Create EXPORTS edges from file nodes to explicitly exported symbols."""
        for file_path, sym_nodes in self.symbols_by_file.items():
            src_file = self.file_nodes_by_path.get(file_path)
            if src_file is None:
                continue

            # 1. Symbols marked `is_exported=True` by Stage 3 Tree-sitter parser
            for sym in sym_nodes:
                if sym.metadata.get("is_exported"):
                    self._add_edge(
                        source_node_id=src_file.node_id,
                        target_node_id=sym.node_id,
                        relation_type=GraphRelationshipType.EXPORTS,
                        confidence=1.0,
                        resolution_method=GraphResolutionMethod.STATIC_EXPORT_DECLARED,
                        source_file_path=file_path,
                        source_line=sym.start_line,
                        metadata={"symbol_name": sym.name},
                    )

            # 2. Explicit `__all__` or `export { Foo }` signals from graph_parser
            sig = signals_by_file.get(file_path)
            if sig:
                for exp in sig.exports:
                    local_matches = self.symbols_by_file_and_name.get(
                        (file_path, exp.symbol_name), []
                    )
                    if local_matches:
                        self._add_edge(
                            source_node_id=src_file.node_id,
                            target_node_id=local_matches[0].node_id,
                            relation_type=GraphRelationshipType.EXPORTS,
                            confidence=1.0,
                            resolution_method=GraphResolutionMethod.STATIC_EXPORT_DECLARED,
                            source_file_path=file_path,
                            source_line=exp.line_number,
                            metadata={"symbol_name": exp.symbol_name},
                        )
                    elif exp.symbol_name in self.imported_symbols_by_file.get(file_path, {}):
                        # Re-export of an imported internal symbol
                        re_target = self.imported_symbols_by_file[file_path][exp.symbol_name]
                        self._add_edge(
                            source_node_id=src_file.node_id,
                            target_node_id=re_target,
                            relation_type=GraphRelationshipType.EXPORTS,
                            confidence=0.95,
                            resolution_method=GraphResolutionMethod.STATIC_EXPORT_DECLARED,
                            source_file_path=file_path,
                            source_line=exp.line_number,
                            metadata={"symbol_name": exp.symbol_name, "re_export": True},
                        )

    def resolve_inheritance(self, relationships: list[SymbolRelationship]) -> None:
        """Resolve Stage 3 inherits/implements SymbolRelationships into INHERITS edges."""
        for rel in relationships:
            if rel.relationship_type not in ("inherits", "implements"):
                continue
            src_node = self.symbol_nodes_by_db_id.get(str(rel.source_symbol_id))
            if src_node is None or not src_node.file_path:
                continue

            target_node: BuiltNode | None = None
            confidence = 0.0
            method = GraphResolutionMethod.UNRESOLVED_INTERNAL

            if rel.target_symbol_id and str(rel.target_symbol_id) in self.symbol_nodes_by_db_id:
                target_node = self.symbol_nodes_by_db_id[str(rel.target_symbol_id)]
                confidence = 0.95
                method = GraphResolutionMethod.STATIC_SAME_FILE
            else:
                target_name = rel.target_name.split(".")[-1].strip()
                imported_id = self.imported_symbols_by_file.get(src_node.file_path, {}).get(
                    target_name
                )
                if imported_id and imported_id in self.nodes:
                    target_node = self.nodes[imported_id]
                    confidence = 0.92
                    method = GraphResolutionMethod.STATIC_IMPORTED_SYMBOL
                else:
                    local = self.symbols_by_file_and_name.get(
                        (src_node.file_path, target_name), []
                    )
                    if local:
                        target_node = local[0]
                        confidence = 0.95
                        method = GraphResolutionMethod.STATIC_SAME_FILE
                    else:
                        repo_candidates = [
                            c
                            for c in self.symbols_by_name.get(target_name, [])
                            if c.node_type in (GraphNodeType.CLASS, GraphNodeType.INTERFACE)
                            and c.node_id != src_node.node_id
                        ]
                        if len(repo_candidates) == 1:
                            target_node = repo_candidates[0]
                            confidence = 0.65
                            method = GraphResolutionMethod.INFERRED_UNIQUE_SYMBOL

            if target_node is not None:
                self.class_bases[src_node.node_id].append(target_node.node_id)
                self._add_edge(
                    source_node_id=src_node.node_id,
                    target_node_id=target_node.node_id,
                    relation_type=GraphRelationshipType.INHERITS,
                    confidence=confidence,
                    resolution_method=method,
                    source_file_path=src_node.file_path,
                    source_line=rel.line_number,
                    metadata={"kind": rel.relationship_type, "target_name": rel.target_name},
                )
            else:
                self._record_unresolved(
                    relation_type=GraphRelationshipType.INHERITS.value,
                    source_file_path=src_node.file_path,
                    line=rel.line_number,
                    target=rel.target_name,
                    reason="external_or_ambiguous_base",
                )

    def resolve_calls_and_references(
        self, signals_by_file: dict[str, FileStaticSignals]
    ) -> None:
        """Resolve static CALLS and REFERENCES with conservative confidence scoring."""
        for file_path, sig in signals_by_file.items():
            file_node = self.file_nodes_by_path.get(file_path)
            if file_node is None:
                continue
            file_syms = self.symbols_by_file.get(file_path, [])

            for call in sig.calls:
                caller = self._find_enclosing_node(file_node, file_syms, call.line_number)
                target, conf, method, unresolved_reason = self._resolve_call_target(
                    file_path=file_path,
                    caller=caller,
                    callee_name=call.callee_name,
                    receiver_name=call.receiver_name,
                )
                if target is not None:
                    self._add_edge(
                        source_node_id=caller.node_id,
                        target_node_id=target.node_id,
                        relation_type=GraphRelationshipType.CALLS,
                        confidence=conf,
                        resolution_method=method,
                        source_file_path=file_path,
                        source_line=call.line_number,
                        metadata={
                            "callee_name": call.callee_name,
                            "receiver": call.receiver_name,
                        },
                    )
                elif unresolved_reason is not None:
                    self._record_unresolved(
                        relation_type=GraphRelationshipType.CALLS.value,
                        source_file_path=file_path,
                        line=call.line_number,
                        target=(
                            f"{call.receiver_name}.{call.callee_name}"
                            if call.receiver_name
                            else call.callee_name
                        ),
                        reason=unresolved_reason,
                    )

            for ref in sig.references:
                owner = self._find_enclosing_node(file_node, file_syms, ref.line_number)
                target, conf, method = self._resolve_reference_target(
                    file_path=file_path, owner=owner, target_name=ref.target_name
                )
                if target is not None:
                    self._add_edge(
                        source_node_id=owner.node_id,
                        target_node_id=target.node_id,
                        relation_type=GraphRelationshipType.REFERENCES,
                        confidence=conf,
                        resolution_method=method,
                        source_file_path=file_path,
                        source_line=ref.line_number,
                        metadata={
                            "reference_kind": ref.reference_kind,
                            "target_name": ref.target_name,
                        },
                    )

    def _find_enclosing_node(
        self, file_node: BuiltNode, file_syms: list[BuiltNode], line: int
    ) -> BuiltNode:
        """Find the innermost symbol node enclosing `line`, falling back to `file_node`."""
        enclosing = [
            s
            for s in file_syms
            if s.start_line is not None
            and s.end_line is not None
            and s.start_line <= line <= s.end_line
        ]
        if not enclosing:
            return file_node
        enclosing.sort(key=lambda s: ((s.end_line or 0) - (s.start_line or 0), s.start_line or 0))
        return enclosing[0]

    def _resolve_call_target(
        self,
        *,
        file_path: str,
        caller: BuiltNode,
        callee_name: str,
        receiver_name: str | None,
    ) -> tuple[BuiltNode | None, float, GraphResolutionMethod, str | None]:
        # 1. `self.method()` / `cls.method()` / `this.method()` inside a class method
        if receiver_name in ("self", "cls", "this"):
            class_node_id = (
                caller.node_id
                if caller.node_type == GraphNodeType.CLASS
                else caller.metadata.get("parent_node_id")
            )
            if isinstance(class_node_id, str):
                direct = self.methods_by_class_id.get(class_node_id, {}).get(callee_name)
                if direct is not None:
                    return direct, 0.92, GraphResolutionMethod.STATIC_CLASS_MEMBER, None
                for base_id in self.class_bases.get(class_node_id, []):
                    inherited = self.methods_by_class_id.get(base_id, {}).get(callee_name)
                    if inherited is not None:
                        return inherited, 0.85, GraphResolutionMethod.STATIC_CLASS_MEMBER, None
            return None, 0.0, GraphResolutionMethod.UNRESOLVED_INTERNAL, "unresolved_class_member"

        # 2. Qualified module/class receiver call: `imported_mod.fn()` or `ClassName.method()`
        if receiver_name:
            base_recv = receiver_name.split(".")[-1]
            imp_file_id = self.imported_files_by_file.get(file_path, {}).get(base_recv)
            if imp_file_id and imp_file_id in self.nodes:
                imp_file_path = self.nodes[imp_file_id].file_path or ""
                matches = self.symbols_by_file_and_name.get((imp_file_path, callee_name), [])
                if matches:
                    return matches[0], 0.90, GraphResolutionMethod.STATIC_IMPORTED_SYMBOL, None

            imp_sym_id = self.imported_symbols_by_file.get(file_path, {}).get(base_recv)
            if imp_sym_id and imp_sym_id in self.methods_by_class_id:
                meth = self.methods_by_class_id[imp_sym_id].get(callee_name)
                if meth is not None:
                    return meth, 0.88, GraphResolutionMethod.STATIC_CLASS_MEMBER, None

            local_cls = [
                n
                for n in self.symbols_by_file_and_name.get((file_path, base_recv), [])
                if n.node_type == GraphNodeType.CLASS
            ]
            if local_cls:
                meth = self.methods_by_class_id.get(local_cls[0].node_id, {}).get(callee_name)
                if meth is not None:
                    return meth, 0.90, GraphResolutionMethod.STATIC_CLASS_MEMBER, None

            # Only infer unique method name if it exists in the repo and has exactly 1 candidate
            method_candidates = [
                n
                for n in self.symbols_by_name.get(callee_name, [])
                if n.node_type == GraphNodeType.METHOD and n.language == caller.language
            ]
            if len(method_candidates) == 1:
                return (
                    method_candidates[0],
                    0.50,
                    GraphResolutionMethod.INFERRED_UNIQUE_SYMBOL,
                    None,
                )
            if len(method_candidates) > 1:
                return None, 0.0, GraphResolutionMethod.INFERRED_AMBIGUOUS, "ambiguous_method_call"
            return None, 0.0, GraphResolutionMethod.UNRESOLVED_EXTERNAL, None

        # 3. Direct unqualified call: imported symbol -> same-file symbol -> unique repo symbol
        imp_sym_id = self.imported_symbols_by_file.get(file_path, {}).get(callee_name)
        if imp_sym_id and imp_sym_id in self.nodes:
            return (
                self.nodes[imp_sym_id],
                0.90,
                GraphResolutionMethod.STATIC_IMPORTED_SYMBOL,
                None,
            )

        local_matches = [
            n
            for n in self.symbols_by_file_and_name.get((file_path, callee_name), [])
            if n.node_type in (GraphNodeType.FUNCTION, GraphNodeType.CLASS, GraphNodeType.METHOD)
            and n.node_id != caller.node_id
        ]
        if len(local_matches) == 1:
            return local_matches[0], 0.92, GraphResolutionMethod.STATIC_SAME_FILE, None

        repo_matches = [
            n
            for n in self.symbols_by_name.get(callee_name, [])
            if n.node_type in (GraphNodeType.FUNCTION, GraphNodeType.CLASS)
            and n.language == caller.language
            and n.node_id != caller.node_id
        ]
        if len(repo_matches) == 1:
            return repo_matches[0], 0.55, GraphResolutionMethod.INFERRED_UNIQUE_SYMBOL, None
        if len(repo_matches) > 1:
            return None, 0.0, GraphResolutionMethod.INFERRED_AMBIGUOUS, "ambiguous_function_call"

        return None, 0.0, GraphResolutionMethod.UNRESOLVED_EXTERNAL, None

    def _resolve_reference_target(
        self, *, file_path: str, owner: BuiltNode, target_name: str
    ) -> tuple[BuiltNode | None, float, GraphResolutionMethod]:
        imp_sym_id = self.imported_symbols_by_file.get(file_path, {}).get(target_name)
        if imp_sym_id and imp_sym_id in self.nodes and imp_sym_id != owner.node_id:
            return self.nodes[imp_sym_id], 0.85, GraphResolutionMethod.STATIC_IMPORTED_SYMBOL

        local = [
            n
            for n in self.symbols_by_file_and_name.get((file_path, target_name), [])
            if n.node_id != owner.node_id
        ]
        if len(local) == 1:
            return local[0], 0.88, GraphResolutionMethod.STATIC_SAME_FILE

        repo_types = [
            n
            for n in self.symbols_by_name.get(target_name, [])
            if n.node_type
            in (GraphNodeType.CLASS, GraphNodeType.INTERFACE, GraphNodeType.TYPE)
            and n.language == owner.language
            and n.node_id != owner.node_id
        ]
        if len(repo_types) == 1:
            return repo_types[0], 0.55, GraphResolutionMethod.INFERRED_UNIQUE_SYMBOL

        return None, 0.0, GraphResolutionMethod.UNRESOLVED_INTERNAL


def _norm_posix(path: PurePosixPath) -> str:
    parts: list[str] = []
    for part in path.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)
