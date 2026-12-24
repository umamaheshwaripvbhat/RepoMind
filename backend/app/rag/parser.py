"""Pure Tree-sitter AST parser for Python, JavaScript, and TypeScript/TSX.

Why Tree-sitter?
Regexes break easily on nested functions, multiline signatures, decorators, and
TypeScript generics. Tree-sitter parses source code into a real Concrete/Abstract
Syntax Tree with exact byte offsets and 1-based line/column coordinates—and even
recovers gracefully when a file has syntax errors.

All returned line and column coordinates are strictly 1-based inclusive.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

TREE_SITTER_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
}


@dataclass(slots=True)
class ParsedSymbol:
    local_id: str
    symbol_name: str
    qualified_name: str
    symbol_type: str  # function, class, method, interface, type, enum, property, module
    language: str
    parent_local_id: str | None
    start_line: int  # 1-based inclusive
    end_line: int  # 1-based inclusive
    start_column: int  # 1-based inclusive Unicode character column
    end_column: int  # 1-based inclusive Unicode character column
    start_byte: int
    end_byte: int
    signature: str | None
    parameters: list[str]
    docstring: str | None
    is_exported: bool
    content_hash: str
    source_text: str


@dataclass(slots=True)
class ParsedImport:
    source_module: str
    imported_names: list[str]
    alias: str | None
    import_kind: str  # import, from_import, es_import, es_export_from, require
    is_relative: bool
    line_number: int  # 1-based
    raw_statement: str


@dataclass(slots=True)
class ParsedRelationship:
    source_local_id: str
    target_local_id: str | None
    target_name: str
    relationship_type: str  # inherits, implements, defines_method, defines_nested
    resolution_status: str  # static_verified, inferred, unresolved
    line_number: int  # 1-based


@dataclass(slots=True)
class SyntaxErrorRecord:
    line_number: int
    column: int
    message: str


@dataclass(slots=True)
class ParsedFileResult:
    file_path: str
    language: str
    parser_type: str  # tree_sitter, fallback, none
    parse_status: str  # pending, parsed, partial, failed, skipped
    symbols: list[ParsedSymbol] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)
    relationships: list[ParsedRelationship] = field(default_factory=list)
    syntax_errors: list[SyntaxErrorRecord] = field(default_factory=list)


_LANGUAGE_CACHE: dict[str, Language] = {}


def _get_ts_language(grammar_key: str) -> Language:
    if grammar_key not in _LANGUAGE_CACHE:
        if grammar_key == "python":
            _LANGUAGE_CACHE[grammar_key] = Language(tree_sitter_python.language())
        elif grammar_key == "javascript":
            _LANGUAGE_CACHE[grammar_key] = Language(tree_sitter_javascript.language())
        elif grammar_key == "typescript":
            _LANGUAGE_CACHE[grammar_key] = Language(tree_sitter_typescript.language_typescript())
        elif grammar_key == "tsx":
            _LANGUAGE_CACHE[grammar_key] = Language(tree_sitter_typescript.language_tsx())
        else:
            raise ValueError(f"Unsupported Tree-sitter grammar: {grammar_key}")
    return _LANGUAGE_CACHE[grammar_key]


def detect_tree_sitter_grammar(file_path: str) -> str | None:
    """Return Tree-sitter grammar key for supported languages, else None."""
    return TREE_SITTER_EXTENSIONS.get(Path(file_path).suffix.lower())


def _node_text(source_bytes: bytes, node: Node) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _build_line_slices(source_bytes: bytes) -> list[bytes]:
    return [line.rstrip(b"\r") for line in source_bytes.split(b"\n")]


def _byte_col_to_char_col(line_bytes: bytes, byte_col: int) -> int:
    """Convert Tree-sitter 0-based UTF-8 byte offset on a line to 0-based Unicode char count."""
    clamped = max(0, min(byte_col, len(line_bytes)))
    return len(line_bytes[:clamped].decode("utf-8", errors="replace"))


def _node_span(line_slices: list[bytes], node: Node) -> tuple[int, int, int, int]:
    """Return 1-based inclusive (start_line, end_line, start_column, end_column).

    Tree-sitter uses 0-based rows and 0-based UTF-8 byte columns where start_point is
    inclusive and end_point is exclusive. We normalize to 1-based inclusive lines and
    1-based inclusive Unicode character columns so backend AST spans and frontend
    code viewer highlights match consistently.
    """
    if not line_slices:
        return 1, 1, 1, 1

    start_row, start_byte_col = node.start_point
    end_row, end_byte_col = node.end_point

    if end_byte_col == 0 and end_row > start_row:
        end_row -= 1
        prev_line = line_slices[min(end_row, len(line_slices) - 1)]
        end_char_inclusive = max(1, len(prev_line.decode("utf-8", errors="replace")))
    else:
        end_line_bytes = line_slices[min(end_row, len(line_slices) - 1)]
        end_char_inclusive = max(1, _byte_col_to_char_col(end_line_bytes, end_byte_col))

    start_line_bytes = line_slices[min(start_row, len(line_slices) - 1)]
    start_char_inclusive = _byte_col_to_char_col(start_line_bytes, start_byte_col) + 1

    start_line = start_row + 1
    end_line = max(start_line, end_row + 1)
    if start_line == end_line and end_char_inclusive < start_char_inclusive:
        end_char_inclusive = start_char_inclusive

    return start_line, end_line, start_char_inclusive, end_char_inclusive


def _extract_signature(source_text: str, max_len: int = 240) -> str | None:
    lines = [line.strip() for line in source_text.splitlines() if line.strip()]
    if not lines:
        return None
    sig_parts: list[str] = []
    for line in lines[:5]:
        sig_parts.append(line)
        if line.endswith(":") or line.endswith("{") or "=>" in line:
            break
    joined = " ".join(sig_parts)
    if len(joined) > max_len:
        return f"{joined[: max_len - 3]}..."
    return joined


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _collect_syntax_errors(
    root: Node, line_slices: list[bytes], limit: int = 25
) -> list[SyntaxErrorRecord]:
    errors: list[SyntaxErrorRecord] = []
    stack: list[Node] = [root]
    while stack and len(errors) < limit:
        node = stack.pop()
        if node.type == "ERROR":
            s_line, _, s_col, _ = _node_span(line_slices, node)
            errors.append(
                SyntaxErrorRecord(
                    line_number=s_line,
                    column=s_col,
                    message=f"Syntax error near line {s_line}",
                )
            )
            continue
        if node.is_missing:
            s_line, _, s_col, _ = _node_span(line_slices, node)
            errors.append(
                SyntaxErrorRecord(
                    line_number=s_line,
                    column=s_col,
                    message=f"Missing expected token '{node.type}' at line {s_line}",
                )
            )
            continue
        if node.has_error:
            for child in reversed(node.children):
                stack.append(child)
    return errors


def _extract_python_docstring(source_bytes: bytes, body_node: Node | None) -> str | None:
    if body_node is None or not body_node.named_children:
        return None
    first_stmt = body_node.named_children[0]
    if first_stmt.type == "expression_statement" and first_stmt.named_children:
        expr = first_stmt.named_children[0]
        if expr.type == "string":
            raw = _node_text(source_bytes, expr).strip()
            for quote in ('"""', "'''", '"', "'"):
                if raw.startswith(quote) and raw.endswith(quote) and len(raw) >= 2 * len(quote):
                    return raw[len(quote) : -len(quote)].strip()[:500]
    return None


def _extract_python_parameters(source_bytes: bytes, params_node: Node | None) -> list[str]:
    if params_node is None:
        return []
    params: list[str] = []
    for child in params_node.named_children:
        if child.type == "identifier":
            params.append(_node_text(source_bytes, child))
        elif child.type in (
            "default_parameter",
            "typed_parameter",
            "typed_default_parameter",
            "list_splat_pattern",
            "dictionary_splat_pattern",
        ):
            params.append(_node_text(source_bytes, child).strip())
    return params


def _extract_python_bases(source_bytes: bytes, class_node: Node) -> list[str]:
    superclasses = class_node.child_by_field_name("superclasses")
    if superclasses is None:
        return []
    bases: list[str] = []
    for child in superclasses.named_children:
        if child.type in ("identifier", "attribute", "subscript"):
            bases.append(_node_text(source_bytes, child).strip())
    return bases


def _parse_python(
    file_path: str, source_bytes: bytes, line_slices: list[bytes], root: Node
) -> tuple[list[ParsedSymbol], list[ParsedImport], list[ParsedRelationship]]:
    symbols: list[ParsedSymbol] = []
    imports: list[ParsedImport] = []
    relationships: list[ParsedRelationship] = []
    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"sym_{counter}"

    def visit(
        node: Node,
        parent_id: str | None = None,
        parent_qual: str | None = None,
        parent_kind: str | None = None,
        decorated_outer: Node | None = None,
    ) -> None:
        if node.type == "decorated_definition":
            for child in node.named_children:
                if child.type in ("function_definition", "class_definition"):
                    visit(child, parent_id, parent_qual, parent_kind, decorated_outer=node)
            return

        if node.type == "import_statement":
            raw = _node_text(source_bytes, node).strip()
            for child in node.named_children:
                if child.type == "dotted_name":
                    mod = _node_text(source_bytes, child).strip()
                    imports.append(
                        ParsedImport(
                            source_module=mod,
                            imported_names=[],
                            alias=None,
                            import_kind="import",
                            is_relative=False,
                            line_number=node.start_point[0] + 1,
                            raw_statement=raw,
                        )
                    )
                elif child.type == "aliased_import":
                    name_node = child.child_by_field_name("name")
                    alias_node = child.child_by_field_name("alias")
                    mod = _node_text(source_bytes, name_node).strip() if name_node else raw
                    alias = _node_text(source_bytes, alias_node).strip() if alias_node else None
                    imports.append(
                        ParsedImport(
                            source_module=mod,
                            imported_names=[],
                            alias=alias,
                            import_kind="import",
                            is_relative=False,
                            line_number=node.start_point[0] + 1,
                            raw_statement=raw,
                        )
                    )
            return

        if node.type == "import_from_statement":
            raw = _node_text(source_bytes, node).strip()
            module_node = node.child_by_field_name("module_name")
            source_module = _node_text(source_bytes, module_node).strip() if module_node else ""
            is_relative = source_module.startswith(".")
            imported_names: list[str] = []
            for child in node.named_children:
                if child == module_node:
                    continue
                if child.type == "dotted_name":
                    imported_names.append(_node_text(source_bytes, child).strip())
                elif child.type == "aliased_import":
                    n = child.child_by_field_name("name")
                    if n:
                        imported_names.append(_node_text(source_bytes, n).strip())
                elif child.type == "wildcard_import":
                    imported_names.append("*")
            imports.append(
                ParsedImport(
                    source_module=source_module or ".",
                    imported_names=imported_names,
                    alias=None,
                    import_kind="from_import",
                    is_relative=is_relative,
                    line_number=node.start_point[0] + 1,
                    raw_statement=raw,
                )
            )
            return

        if node.type == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = decorated_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            body = node.child_by_field_name("body")

            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="class",
                    language="python",
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=[],
                    docstring=_extract_python_docstring(source_bytes, body),
                    is_exported=parent_id is None and not name.startswith("_"),
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            for base_name in _extract_python_bases(source_bytes, node):
                relationships.append(
                    ParsedRelationship(
                        source_local_id=local_id,
                        target_local_id=None,
                        target_name=base_name,
                        relationship_type="inherits",
                        resolution_status="static_verified",
                        line_number=node.start_point[0] + 1,
                    )
                )
            if body:
                for child in body.named_children:
                    visit(child, local_id, qual, "class")
            return

        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = decorated_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            body = node.child_by_field_name("body")
            params = _extract_python_parameters(
                source_bytes, node.child_by_field_name("parameters")
            )

            sym_type = "method" if parent_kind == "class" else "function"
            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)

            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type=sym_type,
                    language="python",
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=params,
                    docstring=_extract_python_docstring(source_bytes, body),
                    is_exported=parent_id is None and not name.startswith("_"),
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            if parent_id is not None:
                relationships.append(
                    ParsedRelationship(
                        source_local_id=parent_id,
                        target_local_id=local_id,
                        target_name=qual,
                        relationship_type=(
                            "defines_method" if sym_type == "method" else "defines_nested"
                        ),
                        resolution_status="static_verified",
                        line_number=node.start_point[0] + 1,
                    )
                )
            if body:
                for child in body.named_children:
                    visit(child, local_id, qual, sym_type)
            return

        for child in node.named_children:
            visit(child, parent_id, parent_qual, parent_kind)

    visit(root)
    return symbols, imports, relationships


def _strip_quotes(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"', "`"):
        return cleaned[1:-1]
    return cleaned


def _extract_js_ts_parameters(source_bytes: bytes, params_node: Node | None) -> list[str]:
    if params_node is None:
        return []
    params: list[str] = []
    for child in params_node.named_children:
        text = _node_text(source_bytes, child).strip()
        if text:
            params.append(text)
    return params


def _extract_js_ts_leading_doc(source_bytes: bytes, node: Node) -> str | None:
    prev = node.prev_named_sibling
    if prev and prev.type == "comment":
        text = _node_text(source_bytes, prev).strip()
        if text.startswith("/**") and text.endswith("*/"):
            return text[3:-2].strip()[:500]
    return None


def _parse_js_ts(
    language: str, source_bytes: bytes, line_slices: list[bytes], root: Node
) -> tuple[list[ParsedSymbol], list[ParsedImport], list[ParsedRelationship]]:
    symbols: list[ParsedSymbol] = []
    imports: list[ParsedImport] = []
    relationships: list[ParsedRelationship] = []
    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"sym_{counter}"

    def extract_es_import(node: Node, kind: str) -> None:
        raw = _node_text(source_bytes, node).strip()
        source_node = node.child_by_field_name("source")
        if source_node is None:
            return
        source_module = _strip_quotes(_node_text(source_bytes, source_node))
        imported_names: list[str] = []
        alias: str | None = None

        for child in node.named_children:
            if child.type == "import_clause":
                for clause_child in child.named_children:
                    if clause_child.type == "identifier":
                        imported_names.append(_node_text(source_bytes, clause_child).strip())
                    elif clause_child.type == "namespace_import":
                        ns_ident = next(
                            (c for c in clause_child.named_children if c.type == "identifier"),
                            None,
                        )
                        alias = _node_text(source_bytes, ns_ident).strip() if ns_ident else "*"
                        imported_names.append("*")
                    elif clause_child.type == "named_imports":
                        for spec in clause_child.named_children:
                            if spec.type == "import_specifier":
                                name_n = spec.child_by_field_name("name")
                                if name_n:
                                    imported_names.append(_node_text(source_bytes, name_n).strip())
            elif child.type == "export_clause":
                for spec in child.named_children:
                    if spec.type == "export_specifier":
                        name_n = spec.child_by_field_name("name")
                        if name_n:
                            imported_names.append(_node_text(source_bytes, name_n).strip())

        imports.append(
            ParsedImport(
                source_module=source_module,
                imported_names=imported_names,
                alias=alias,
                import_kind=kind,
                is_relative=source_module.startswith("."),
                line_number=node.start_point[0] + 1,
                raw_statement=raw,
            )
        )

    def extract_class_heritage(class_node: Node, class_local_id: str) -> None:
        for child in class_node.named_children:
            if child.type == "class_heritage":
                for clause in child.named_children:
                    if clause.type == "extends_clause":
                        for target in clause.named_children:
                            if target.type in (
                                "identifier",
                                "type_identifier",
                                "member_expression",
                            ):
                                relationships.append(
                                    ParsedRelationship(
                                        source_local_id=class_local_id,
                                        target_local_id=None,
                                        target_name=_node_text(source_bytes, target).strip(),
                                        relationship_type="inherits",
                                        resolution_status="static_verified",
                                        line_number=clause.start_point[0] + 1,
                                    )
                                )
                    elif clause.type == "implements_clause":
                        for target in clause.named_children:
                            if target.type in ("type_identifier", "generic_type", "identifier"):
                                relationships.append(
                                    ParsedRelationship(
                                        source_local_id=class_local_id,
                                        target_local_id=None,
                                        target_name=_node_text(source_bytes, target).strip(),
                                        relationship_type="implements",
                                        resolution_status="static_verified",
                                        line_number=clause.start_point[0] + 1,
                                    )
                                )
                    elif clause.type in ("identifier", "member_expression"):
                        # JS tree-sitter emits extends target directly under class_heritage
                        relationships.append(
                            ParsedRelationship(
                                source_local_id=class_local_id,
                                target_local_id=None,
                                target_name=_node_text(source_bytes, clause).strip(),
                                relationship_type="inherits",
                                resolution_status="static_verified",
                                line_number=clause.start_point[0] + 1,
                            )
                        )

    def visit(
        node: Node,
        parent_id: str | None = None,
        parent_qual: str | None = None,
        parent_kind: str | None = None,
        is_exported: bool = False,
        export_outer: Node | None = None,
    ) -> None:
        if node.type == "import_statement":
            extract_es_import(node, "es_import")
            return

        if node.type == "export_statement":
            if node.child_by_field_name("source") is not None:
                extract_es_import(node, "es_export_from")
                return
            decl = node.child_by_field_name("declaration")
            if decl is not None:
                visit(
                    decl,
                    parent_id,
                    parent_qual,
                    parent_kind,
                    is_exported=True,
                    export_outer=node,
                )
                return
            for child in node.named_children:
                visit(
                    child,
                    parent_id,
                    parent_qual,
                    parent_kind,
                    is_exported=True,
                    export_outer=node,
                )
            return

        if node.type in ("class_declaration", "abstract_class_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = export_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)

            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="class",
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=[],
                    docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                    is_exported=is_exported,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            extract_class_heritage(node, local_id)
            body = node.child_by_field_name("body")
            if body:
                for child in body.named_children:
                    visit(child, local_id, qual, "class")
            return

        if node.type == "interface_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = export_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="interface",
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=[],
                    docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                    is_exported=is_exported,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            return

        if node.type == "type_alias_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = export_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="type",
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=[],
                    docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                    is_exported=is_exported,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            return

        if node.type == "enum_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = export_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="enum",
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=[],
                    docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                    is_exported=is_exported,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            return

        if node.type == "method_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, node)
            params = _extract_js_ts_parameters(source_bytes, node.child_by_field_name("parameters"))
            s_line, e_line, s_col, e_col = _node_span(line_slices, node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type="method",
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=node.start_byte,
                    end_byte=node.end_byte,
                    signature=_extract_signature(src),
                    parameters=params,
                    docstring=_extract_js_ts_leading_doc(source_bytes, node),
                    is_exported=False,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            if parent_id is not None:
                relationships.append(
                    ParsedRelationship(
                        source_local_id=parent_id,
                        target_local_id=local_id,
                        target_name=qual,
                        relationship_type="defines_method",
                        resolution_status="static_verified",
                        line_number=node.start_point[0] + 1,
                    )
                )
            body = node.child_by_field_name("body")
            if body:
                for child in body.named_children:
                    visit(child, local_id, qual, "method")
            return

        if node.type in ("function_declaration", "generator_function_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            span_node = export_outer or node
            name = _node_text(source_bytes, name_node).strip()
            qual = f"{parent_qual}.{name}" if parent_qual else name
            local_id = next_id()
            src = _node_text(source_bytes, span_node)
            params = _extract_js_ts_parameters(source_bytes, node.child_by_field_name("parameters"))
            sym_type = "function"
            s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
            symbols.append(
                ParsedSymbol(
                    local_id=local_id,
                    symbol_name=name,
                    qualified_name=qual,
                    symbol_type=sym_type,
                    language=language,
                    parent_local_id=parent_id,
                    start_line=s_line,
                    end_line=e_line,
                    start_column=s_col,
                    end_column=e_col,
                    start_byte=span_node.start_byte,
                    end_byte=span_node.end_byte,
                    signature=_extract_signature(src),
                    parameters=params,
                    docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                    is_exported=is_exported,
                    content_hash=_hash_text(src),
                    source_text=src,
                )
            )
            if parent_id is not None:
                relationships.append(
                    ParsedRelationship(
                        source_local_id=parent_id,
                        target_local_id=local_id,
                        target_name=qual,
                        relationship_type="defines_nested",
                        resolution_status="static_verified",
                        line_number=node.start_point[0] + 1,
                    )
                )
            body = node.child_by_field_name("body")
            if body:
                for child in body.named_children:
                    visit(child, local_id, qual, sym_type)
            return

        if node.type in ("lexical_declaration", "variable_declaration"):
            span_node = export_outer or node
            for declarator in node.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name_node = declarator.child_by_field_name("name")
                value_node = declarator.child_by_field_name("value")
                if name_node is None or value_node is None:
                    continue

                # CommonJS require('module') detection
                if value_node.type == "call_expression":
                    fn_node = value_node.child_by_field_name("function")
                    args_node = value_node.child_by_field_name("arguments")
                    if (
                        fn_node
                        and _node_text(source_bytes, fn_node).strip() == "require"
                        and args_node
                        and args_node.named_children
                    ):
                        first_arg = args_node.named_children[0]
                        if first_arg.type == "string":
                            mod = _strip_quotes(_node_text(source_bytes, first_arg))
                            imports.append(
                                ParsedImport(
                                    source_module=mod,
                                    imported_names=[_node_text(source_bytes, name_node).strip()],
                                    alias=None,
                                    import_kind="require",
                                    is_relative=mod.startswith("."),
                                    line_number=node.start_point[0] + 1,
                                    raw_statement=_node_text(source_bytes, span_node).strip(),
                                )
                            )
                    continue

                if value_node.type in ("arrow_function", "function_expression") and (
                    name_node.type == "identifier"
                ):
                    name = _node_text(source_bytes, name_node).strip()
                    qual = f"{parent_qual}.{name}" if parent_qual else name
                    local_id = next_id()
                    src = _node_text(source_bytes, span_node)
                    params = _extract_js_ts_parameters(
                        source_bytes, value_node.child_by_field_name("parameters")
                    )
                    sym_type = "function"
                    s_line, e_line, s_col, e_col = _node_span(line_slices, span_node)
                    symbols.append(
                        ParsedSymbol(
                            local_id=local_id,
                            symbol_name=name,
                            qualified_name=qual,
                            symbol_type=sym_type,
                            language=language,
                            parent_local_id=parent_id,
                            start_line=s_line,
                            end_line=e_line,
                            start_column=s_col,
                            end_column=e_col,
                            start_byte=span_node.start_byte,
                            end_byte=span_node.end_byte,
                            signature=_extract_signature(src),
                            parameters=params,
                            docstring=_extract_js_ts_leading_doc(source_bytes, span_node),
                            is_exported=is_exported,
                            content_hash=_hash_text(src),
                            source_text=src,
                        )
                    )
                    if parent_id is not None:
                        relationships.append(
                            ParsedRelationship(
                                source_local_id=parent_id,
                                target_local_id=local_id,
                                target_name=qual,
                                relationship_type="defines_nested",
                                resolution_status="static_verified",
                                line_number=node.start_point[0] + 1,
                            )
                        )
                    body = value_node.child_by_field_name("body")
                    if body:
                        for child in body.named_children:
                            visit(child, local_id, qual, sym_type)
            return

        for child in node.named_children:
            visit(child, parent_id, parent_qual, parent_kind)

    visit(root)
    return symbols, imports, relationships


def parse_source_file(*, file_path: str, source_text: str, language: str) -> ParsedFileResult:
    """Parse Python, JavaScript, or TypeScript with Tree-sitter; signal fallback otherwise."""
    grammar_key = detect_tree_sitter_grammar(file_path)
    if grammar_key is None:
        return ParsedFileResult(
            file_path=file_path,
            language=language,
            parser_type="fallback",
            parse_status="parsed",
        )

    canonical_lang = "typescript" if grammar_key == "tsx" else grammar_key
    parser = Parser(_get_ts_language(grammar_key))
    source_bytes = source_text.encode("utf-8")
    line_slices = _build_line_slices(source_bytes)
    tree = parser.parse(source_bytes)
    root = tree.root_node

    syntax_errors = _collect_syntax_errors(root, line_slices) if root.has_error else []

    if grammar_key == "python":
        symbols, imports, relationships = _parse_python(
            file_path, source_bytes, line_slices, root
        )
    else:
        symbols, imports, relationships = _parse_js_ts(
            canonical_lang, source_bytes, line_slices, root
        )

    parse_status = "partial" if syntax_errors else "parsed"
    return ParsedFileResult(
        file_path=file_path,
        language=canonical_lang,
        parser_type="tree_sitter",
        parse_status=parse_status,
        symbols=symbols,
        imports=imports,
        relationships=relationships,
        syntax_errors=syntax_errors,
    )
