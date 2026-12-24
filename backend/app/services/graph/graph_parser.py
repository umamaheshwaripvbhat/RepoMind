"""Tree-sitter static call, reference, and export signal extractor for Python, JS, and TS.

Reuses the existing Stage 3 Tree-sitter language cache in `app.rag.parser` and treats
all repository files strictly as static text (never executes user code).
"""

from __future__ import annotations

from pathlib import Path

from tree_sitter import Node, Parser

from app.rag.parser import _get_ts_language, _node_text, detect_tree_sitter_grammar
from app.services.graph.graph_types import (
    ExtractedStaticCall,
    ExtractedStaticExport,
    ExtractedStaticReference,
    FileStaticSignals,
)

# Common builtins / keywords excluded from unresolved reference noise
_PYTHON_BUILTINS: frozenset[str] = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "bytes",
        "callable",
        "chr",
        "classmethod",
        "dict",
        "dir",
        "enumerate",
        "filter",
        "float",
        "frozenset",
        "getattr",
        "hasattr",
        "hash",
        "hex",
        "id",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "object",
        "open",
        "ord",
        "pow",
        "print",
        "property",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "setattr",
        "slice",
        "sorted",
        "staticmethod",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "vars",
        "zip",
        "None",
        "True",
        "False",
        "Any",
        "Optional",
        "Union",
        "Sequence",
        "Mapping",
        "Callable",
        "Literal",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "RuntimeError",
    }
)

_JS_TS_BUILTINS: frozenset[str] = frozenset(
    {
        "Array",
        "Boolean",
        "Date",
        "Error",
        "Function",
        "JSON",
        "Map",
        "Math",
        "Number",
        "Object",
        "Promise",
        "Record",
        "RegExp",
        "Set",
        "String",
        "Symbol",
        "URL",
        "console",
        "document",
        "fetch",
        "globalThis",
        "parseInt",
        "parseFloat",
        "setTimeout",
        "clearTimeout",
        "setInterval",
        "clearInterval",
        "window",
        "undefined",
        "null",
        "string",
        "number",
        "boolean",
        "void",
        "never",
        "unknown",
        "any",
        "Partial",
        "Required",
        "Readonly",
        "Pick",
        "Omit",
    }
)


def extract_static_signals_from_source(file_path: str, source_text: str) -> FileStaticSignals:
    """Extract static calls, type/symbol references, and explicit exports via Tree-sitter."""
    grammar = detect_tree_sitter_grammar(file_path)
    if grammar is None or not source_text.strip():
        return FileStaticSignals()

    source_bytes = source_text.encode("utf-8", errors="replace")
    parser = Parser(_get_ts_language(grammar))
    tree = parser.parse(source_bytes)
    root = tree.root_node

    signals = FileStaticSignals()
    if grammar == "python":
        _walk_python(root, source_bytes, signals)
    else:
        _walk_js_ts(root, source_bytes, signals)
    return signals


def extract_static_signals_from_disk(
    storage_root: str | Path, file_path: str
) -> FileStaticSignals:
    """Safely read a repository file from disk and extract static AST signals."""
    root = Path(storage_root).resolve()
    target = (root / file_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return FileStaticSignals()
    if not target.is_file():
        return FileStaticSignals()
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return FileStaticSignals()
    return extract_static_signals_from_source(file_path, text)


def _walk_python(root: Node, source_bytes: bytes, signals: FileStaticSignals) -> None:
    stack: list[Node] = [root]
    while stack:
        node = stack.pop()
        ntype = node.type
        line = node.start_point[0] + 1

        if ntype == "call":
            func_node = node.child_by_field_name("function")
            if func_node is not None:
                if func_node.type == "identifier":
                    name = _node_text(source_bytes, func_node).strip()
                    if name and name not in _PYTHON_BUILTINS:
                        signals.calls.append(
                            ExtractedStaticCall(
                                callee_name=name, receiver_name=None, line_number=line
                            )
                        )
                elif func_node.type == "attribute":
                    obj_node = func_node.child_by_field_name("object")
                    attr_node = func_node.child_by_field_name("attribute")
                    if attr_node is not None:
                        callee = _node_text(source_bytes, attr_node).strip()
                        receiver = (
                            _node_text(source_bytes, obj_node).strip()
                            if obj_node is not None
                            else None
                        )
                        if callee and callee not in _PYTHON_BUILTINS:
                            signals.calls.append(
                                ExtractedStaticCall(
                                    callee_name=callee,
                                    receiver_name=receiver,
                                    line_number=line,
                                )
                            )
        elif ntype == "type":
            for ident in _collect_identifiers(node, source_bytes):
                if ident not in _PYTHON_BUILTINS:
                    signals.references.append(
                        ExtractedStaticReference(
                            target_name=ident,
                            reference_kind="type_annotation",
                            line_number=line,
                        )
                    )
        elif ntype == "decorator":
            for child in node.named_children:
                if child.type == "identifier":
                    name = _node_text(source_bytes, child).strip()
                    if name and name not in _PYTHON_BUILTINS:
                        signals.references.append(
                            ExtractedStaticReference(
                                target_name=name,
                                reference_kind="decorator",
                                line_number=line,
                            )
                        )
        elif ntype == "assignment":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if (
                left is not None
                and right is not None
                and _node_text(source_bytes, left).strip() == "__all__"
                and right.type in ("list", "tuple")
            ):
                for elem in right.named_children:
                    if elem.type == "string":
                        raw = _node_text(source_bytes, elem).strip().strip("\"'")
                        if raw:
                            signals.exports.append(
                                ExtractedStaticExport(symbol_name=raw, line_number=line)
                            )

        for child in reversed(node.children):
            stack.append(child)


def _walk_js_ts(root: Node, source_bytes: bytes, signals: FileStaticSignals) -> None:
    stack: list[Node] = [root]
    while stack:
        node = stack.pop()
        ntype = node.type
        line = node.start_point[0] + 1

        if ntype in ("call_expression", "new_expression"):
            target = (
                node.child_by_field_name("function")
                if ntype == "call_expression"
                else node.child_by_field_name("constructor")
            )
            if target is not None:
                if target.type == "identifier":
                    name = _node_text(source_bytes, target).strip()
                    if name and name not in _JS_TS_BUILTINS:
                        signals.calls.append(
                            ExtractedStaticCall(
                                callee_name=name, receiver_name=None, line_number=line
                            )
                        )
                elif target.type == "member_expression":
                    obj_node = target.child_by_field_name("object")
                    prop_node = target.child_by_field_name("property")
                    if prop_node is not None:
                        callee = _node_text(source_bytes, prop_node).strip()
                        receiver = (
                            _node_text(source_bytes, obj_node).strip()
                            if obj_node is not None
                            else None
                        )
                        if callee and callee not in _JS_TS_BUILTINS:
                            signals.calls.append(
                                ExtractedStaticCall(
                                    callee_name=callee,
                                    receiver_name=receiver,
                                    line_number=line,
                                )
                            )
        elif ntype == "type_identifier":
            name = _node_text(source_bytes, node).strip()
            if name and name not in _JS_TS_BUILTINS:
                signals.references.append(
                    ExtractedStaticReference(
                        target_name=name,
                        reference_kind="type_annotation",
                        line_number=line,
                    )
                )
        elif ntype == "export_statement":
            for child in node.named_children:
                if child.type == "export_clause":
                    for spec in child.named_children:
                        if spec.type == "export_specifier":
                            name_node = spec.child_by_field_name("name")
                            if name_node is not None:
                                sym = _node_text(source_bytes, name_node).strip()
                                if sym:
                                    signals.exports.append(
                                        ExtractedStaticExport(symbol_name=sym, line_number=line)
                                    )
                elif child.type == "identifier":
                    sym = _node_text(source_bytes, child).strip()
                    if sym:
                        signals.exports.append(
                            ExtractedStaticExport(symbol_name=sym, line_number=line)
                        )

        for child in reversed(node.children):
            stack.append(child)


def _collect_identifiers(node: Node, source_bytes: bytes) -> list[str]:
    names: list[str] = []
    stack: list[Node] = [node]
    while stack:
        curr = stack.pop()
        if curr.type == "identifier":
            val = _node_text(source_bytes, curr).strip()
            if val:
                names.append(val)
        else:
            for ch in reversed(curr.children):
                stack.append(ch)
    return names
