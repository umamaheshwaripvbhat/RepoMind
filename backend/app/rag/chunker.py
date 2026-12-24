"""AST-aware code chunker with controlled oversized splitting and deterministic text fallback.

Why AST-aware chunking?
Naive fixed-character splitting cuts functions in half and strips away class/file context.
This chunker:
1. Keeps complete functions, methods, interfaces, and compact classes intact.
2. Preserves parent class context, file path, branch, and compact import context in
   `embedding_text` (while keeping `content` exact for 1-based line citations).
3. Splits extremely large functions/classes cleanly along line boundaries with overlap.
4. Falls back deterministically for non-AST files (Markdown, JSON, YAML, SQL, etc.).
5. Never emits empty or duplicate chunks.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from app.core.secret_scanner import REDACTED_PLACEHOLDER
from app.rag.parser import ParsedFileResult, ParsedImport, ParsedSymbol

COMPACT_CLASS_MAX_TOKENS = 450
MAX_CHUNK_TOKENS = 600
SPLIT_OVERLAP_LINES = 10
FALLBACK_MAX_LINES = 60
FALLBACK_OVERLAP_LINES = 10


@dataclass(slots=True)
class GeneratedChunk:
    chunk_index: int
    chunk_type: str
    symbol_local_id: str | None
    symbol_name: str | None
    parent_symbol: str | None
    start_line: int  # 1-based inclusive
    end_line: int  # 1-based inclusive
    content: str
    embedding_text: str
    content_hash: str
    token_count: int
    contains_redacted_secrets: bool
    metadata: dict[str, Any] = field(default_factory=dict)


def estimate_tokens(text: str) -> int:
    """Fast, deterministic token count approximation (~4 chars per token for code)."""
    cleaned = text.strip()
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)


def _hash_content(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _format_imports_context(imports: list[ParsedImport], max_lines: int = 8) -> str:
    if not imports:
        return ""
    lines = [imp.raw_statement.splitlines()[0].strip() for imp in imports[:max_lines]]
    return "\n".join(lines)


def _build_embedding_text(
    *,
    file_path: str,
    branch: str,
    language: str,
    chunk_type: str,
    start_line: int,
    end_line: int,
    content: str,
    symbol_name: str | None = None,
    parent_symbol: str | None = None,
    signature: str | None = None,
    docstring: str | None = None,
    imports_context: str = "",
) -> str:
    header_lines = [
        f"File: {file_path}",
        f"Branch: {branch}",
        f"Language: {language}",
        f"Kind: {chunk_type}",
        f"Lines: {start_line}-{end_line}",
    ]
    if parent_symbol and symbol_name:
        header_lines.append(f"Symbol: {parent_symbol}.{symbol_name}")
    elif symbol_name:
        header_lines.append(f"Symbol: {symbol_name}")
    if signature:
        header_lines.append(f"Signature: {signature}")
    if docstring:
        header_lines.append(f"Docstring: {docstring[:220]}")
    if imports_context:
        header_lines.append(f"Imports:\n{imports_context}")
    header_lines.append("---")
    header_lines.append(content)
    return "\n".join(header_lines)


def _split_large_snippet(
    *,
    lines: list[str],
    base_start_line: int,
    max_tokens: int = MAX_CHUNK_TOKENS,
    overlap_lines: int = SPLIT_OVERLAP_LINES,
) -> list[tuple[int, int, str]]:
    """Split an oversized block into overlapping line windows respecting max_tokens."""
    if not lines:
        return []

    max_chars = max_tokens * 4
    parts: list[tuple[int, int, str]] = []
    idx = 0
    total = len(lines)

    while idx < total:
        end_idx = idx
        char_budget = 0
        while end_idx < total:
            line_len = len(lines[end_idx]) + 1
            if end_idx > idx and (char_budget + line_len) > max_chars:
                break
            char_budget += line_len
            end_idx += 1

        snippet = "\n".join(lines[idx:end_idx]).rstrip()
        if snippet.strip():
            parts.append((base_start_line + idx, base_start_line + end_idx - 1, snippet))

        if end_idx >= total:
            break
        next_idx = max(idx + 1, end_idx - overlap_lines)
        idx = next_idx

    return parts


def _chunk_fallback_text(
    *,
    file_path: str,
    branch: str,
    language: str,
    source_text: str,
) -> list[GeneratedChunk]:
    """Deterministic line-window chunker for docs, configs, and non-AST files."""
    raw_lines = source_text.splitlines()
    if not source_text.strip() or not raw_lines:
        return []

    chunks: list[GeneratedChunk] = []
    seen: set[tuple[int, int, str]] = set()
    idx = 0
    total = len(raw_lines)

    while idx < total:
        end_idx = min(total, idx + FALLBACK_MAX_LINES)
        # Prefer breaking cleanly on a blank line near the end of the window
        if end_idx < total:
            for probe in range(end_idx, max(idx + 20, end_idx - 15), -1):
                if probe < total and raw_lines[probe].strip() == "":
                    end_idx = probe + 1
                    break

        snippet = "\n".join(raw_lines[idx:end_idx]).strip("\n")
        if snippet.strip():
            # Enforce token ceiling even on very long single-line JSON/configs
            if estimate_tokens(snippet) > MAX_CHUNK_TOKENS:
                sub_parts = _split_large_snippet(
                    lines=raw_lines[idx:end_idx],
                    base_start_line=idx + 1,
                )
            else:
                sub_parts = [(idx + 1, end_idx, snippet)]

            for s_line, e_line, part_text in sub_parts:
                c_hash = _hash_content(part_text)
                dedup_key = (s_line, e_line, c_hash)
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                emb_text = _build_embedding_text(
                    file_path=file_path,
                    branch=branch,
                    language=language,
                    chunk_type="text_block",
                    start_line=s_line,
                    end_line=e_line,
                    content=part_text,
                )
                chunks.append(
                    GeneratedChunk(
                        chunk_index=len(chunks),
                        chunk_type="text_block",
                        symbol_local_id=None,
                        symbol_name=None,
                        parent_symbol=None,
                        start_line=s_line,
                        end_line=e_line,
                        content=part_text,
                        embedding_text=emb_text,
                        content_hash=c_hash,
                        token_count=estimate_tokens(part_text),
                        contains_redacted_secrets=REDACTED_PLACEHOLDER in part_text,
                        metadata={"strategy": "text_fallback"},
                    )
                )

        if end_idx >= total:
            break
        idx = max(idx + 1, end_idx - FALLBACK_OVERLAP_LINES)

    return chunks


def generate_code_chunks(
    *,
    parsed: ParsedFileResult,
    source_text: str,
    branch: str,
) -> list[GeneratedChunk]:
    """Generate AST-aware chunks for parsed code or deterministic fallback chunks otherwise."""
    if not source_text.strip():
        return []

    if parsed.parser_type != "tree_sitter" or (not parsed.symbols and not parsed.imports):
        return _chunk_fallback_text(
            file_path=parsed.file_path,
            branch=branch,
            language=parsed.language,
            source_text=source_text,
        )

    all_lines = source_text.splitlines()
    imports_context = _format_imports_context(parsed.imports)
    by_id: dict[str, ParsedSymbol] = {sym.local_id: sym for sym in parsed.symbols}
    children_by_parent: dict[str, list[ParsedSymbol]] = {}
    for sym in parsed.symbols:
        if sym.parent_local_id:
            children_by_parent.setdefault(sym.parent_local_id, []).append(sym)

    chunks: list[GeneratedChunk] = []
    seen: set[tuple[int, int, str]] = set()
    covered_lines: set[int] = set()

    def add_chunk(
        *,
        chunk_type: str,
        symbol_local_id: str | None,
        symbol_name: str | None,
        parent_symbol: str | None,
        start_line: int,
        end_line: int,
        content: str,
        signature: str | None = None,
        docstring: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> None:
        cleaned = content.strip("\n")
        if not cleaned.strip():
            return
        c_hash = _hash_content(cleaned)
        dedup_key = (start_line, end_line, c_hash)
        if dedup_key in seen:
            return
        seen.add(dedup_key)
        for line_no in range(start_line, end_line + 1):
            covered_lines.add(line_no)

        emb_text = _build_embedding_text(
            file_path=parsed.file_path,
            branch=branch,
            language=parsed.language,
            chunk_type=chunk_type,
            start_line=start_line,
            end_line=end_line,
            content=cleaned,
            symbol_name=symbol_name,
            parent_symbol=parent_symbol,
            signature=signature,
            docstring=docstring,
            imports_context=imports_context if chunk_type != "imports" else "",
        )
        chunks.append(
            GeneratedChunk(
                chunk_index=len(chunks),
                chunk_type=chunk_type,
                symbol_local_id=symbol_local_id,
                symbol_name=symbol_name,
                parent_symbol=parent_symbol,
                start_line=start_line,
                end_line=end_line,
                content=cleaned,
                embedding_text=emb_text,
                content_hash=c_hash,
                token_count=estimate_tokens(cleaned),
                contains_redacted_secrets=REDACTED_PLACEHOLDER in cleaned,
                metadata={"strategy": "ast_aware", **(extra_meta or {})},
            )
        )

    # 1. Dedicated imports chunk when file contains imports
    if parsed.imports:
        first_imp_line = min(imp.line_number for imp in parsed.imports)
        last_imp_line = max(imp.line_number for imp in parsed.imports)
        imp_snippet = "\n".join(all_lines[first_imp_line - 1 : last_imp_line])
        add_chunk(
            chunk_type="imports",
            symbol_local_id=None,
            symbol_name=None,
            parent_symbol=None,
            start_line=first_imp_line,
            end_line=last_imp_line,
            content=imp_snippet,
            extra_meta={"import_count": len(parsed.imports)},
        )

    # 2. Emit AST chunks for symbols (handling compact classes vs decomposed classes & huge fns)
    compact_class_ids: set[str] = set()
    for sym in parsed.symbols:
        if sym.symbol_type == "class":
            class_tokens = estimate_tokens(sym.source_text)
            child_methods = children_by_parent.get(sym.local_id, [])
            if class_tokens <= COMPACT_CLASS_MAX_TOKENS or not child_methods:
                compact_class_ids.add(sym.local_id)

    for sym in parsed.symbols:
        # Skip methods already contained inside a compact class chunk
        if sym.parent_local_id in compact_class_ids and sym.symbol_type == "method":
            continue

        parent = by_id.get(sym.parent_local_id) if sym.parent_local_id else None
        parent_name = parent.qualified_name if parent else None

        if sym.symbol_type == "class" and sym.local_id not in compact_class_ids:
            # Emit class header up to first child method so class signature/fields stay visible
            child_methods = sorted(
                children_by_parent.get(sym.local_id, []), key=lambda item: item.start_line
            )
            header_end_line = max(sym.start_line, child_methods[0].start_line - 1)
            header_text = "\n".join(all_lines[sym.start_line - 1 : header_end_line])
            if not header_text.strip():
                header_text = sym.signature
                header_end_line = sym.start_line
            add_chunk(
                chunk_type="class_header",
                symbol_local_id=sym.local_id,
                symbol_name=sym.symbol_name,
                parent_symbol=parent_name,
                start_line=sym.start_line,
                end_line=header_end_line,
                content=header_text,
                signature=sym.signature,
                docstring=sym.docstring,
                extra_meta={"method_count": len(child_methods)},
            )
            continue

        # Functions, methods, interfaces, type aliases, nested functions, and compact classes
        tokens = estimate_tokens(sym.source_text)
        if tokens <= MAX_CHUNK_TOKENS:
            add_chunk(
                chunk_type=sym.symbol_type,
                symbol_local_id=sym.local_id,
                symbol_name=sym.symbol_name,
                parent_symbol=parent_name,
                start_line=sym.start_line,
                end_line=sym.end_line,
                content=sym.source_text,
                signature=sym.signature,
                docstring=sym.docstring,
                extra_meta={"is_exported": sym.is_exported, "parameters": sym.parameters},
            )
        else:
            sym_lines = sym.source_text.splitlines()
            split_parts = _split_large_snippet(
                lines=sym_lines,
                base_start_line=sym.start_line,
                max_tokens=MAX_CHUNK_TOKENS,
                overlap_lines=SPLIT_OVERLAP_LINES,
            )
            for part_idx, (s_line, e_line, part_text) in enumerate(split_parts):
                add_chunk(
                    chunk_type=sym.symbol_type,
                    symbol_local_id=sym.local_id,
                    symbol_name=sym.symbol_name,
                    parent_symbol=parent_name,
                    start_line=s_line,
                    end_line=e_line,
                    content=part_text,
                    signature=sym.signature,
                    docstring=sym.docstring if part_idx == 0 else None,
                    extra_meta={
                        "is_split_part": True,
                        "part_index": part_idx,
                        "total_parts": len(split_parts),
                        "is_exported": sym.is_exported,
                    },
                )

    # 3. Capture significant uncovered module-level code (e.g., constants, router setup, main block)
    # Coalesce consecutive uncovered lines across blank lines (only break on covered symbol lines)
    # so large module-level files (e.g., TS/JS test suites) do not fragment into tiny chunks.
    uncovered_runs: list[tuple[int, int]] = []
    run_start: int | None = None
    last_nonempty: int | None = None
    for line_no in range(1, len(all_lines) + 1):
        if line_no not in covered_lines:
            if all_lines[line_no - 1].strip():
                if run_start is None:
                    run_start = line_no
                last_nonempty = line_no
        else:
            if run_start is not None and last_nonempty is not None:
                uncovered_runs.append((run_start, last_nonempty))
            run_start = None
            last_nonempty = None
    if run_start is not None and last_nonempty is not None:
        uncovered_runs.append((run_start, last_nonempty))

    for s_line, e_line in uncovered_runs:
        snippet = "\n".join(all_lines[s_line - 1 : e_line]).strip()
        if estimate_tokens(snippet) < 12:
            continue
        if estimate_tokens(snippet) > MAX_CHUNK_TOKENS:
            for part_s, part_e, part_text in _split_large_snippet(
                lines=all_lines[s_line - 1 : e_line], base_start_line=s_line
            ):
                add_chunk(
                    chunk_type="module_header",
                    symbol_local_id=None,
                    symbol_name=None,
                    parent_symbol=None,
                    start_line=part_s,
                    end_line=part_e,
                    content=part_text,
                )
        else:
            add_chunk(
                chunk_type="module_header",
                symbol_local_id=None,
                symbol_name=None,
                parent_symbol=None,
                start_line=s_line,
                end_line=e_line,
                content=snippet,
            )

    # If AST yielded zero chunks (e.g. heavily malformed file), fall back safely
    if not chunks:
        return _chunk_fallback_text(
            file_path=parsed.file_path,
            branch=branch,
            language=parsed.language,
            source_text=source_text,
        )

    # Sort chunks deterministically by start_line and re-index
    chunks.sort(key=lambda item: (item.start_line, item.end_line, item.chunk_index))
    for new_idx, chunk in enumerate(chunks):
        chunk.chunk_index = new_idx
    return chunks
