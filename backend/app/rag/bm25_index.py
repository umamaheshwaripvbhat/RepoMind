"""Versioned, atomically published bm25s lexical index with code-aware tokenization.

Why bm25s instead of PostgreSQL tsvector?
- Single primary lexical search engine with zero duplicate indexing overhead.
- Full control over code-aware tokenization: preserves exact identifiers like
  `rotate_refresh_token` and `verifyAccessToken` while ALSO splitting camelCase,
  PascalCase, snake_case, and path segments into searchable sub-tokens.
- Atomic directory publishing: builds in `.staging-{version}/`, verifies manifest and
  index loadability, then atomically renames to `{version}/` so a working index is
  never overwritten by a partial build.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import bm25s

logger = logging.getLogger(__name__)

# Matches identifier-like spans (including underscores) and numeric/alphanumeric tokens
_RAW_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


@dataclass(frozen=True, slots=True)
class TokenizerConfig:
    version: str = "code-v1"
    preserve_exact_identifiers: bool = True
    split_camel_case: bool = True
    split_snake_case: bool = True
    lowercase: bool = True
    min_token_length: int = 2

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class BM25Document:
    chunk_id: str
    file_path: str
    branch: str
    language: str
    symbol_name: str | None
    text: str


@dataclass(frozen=True, slots=True)
class BM25SearchHit:
    chunk_id: str
    score: float
    rank: int  # 1-based rank among filtered results


@dataclass(frozen=True, slots=True)
class BM25SearchOutcome:
    hits: list[BM25SearchHit]
    index_available: bool
    index_version: str | None = None
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class BM25PublishResult:
    index_version: str
    index_dir: str
    doc_count: int
    commit_sha: str | None
    tokenizer_config: dict[str, Any]


def tokenize_code_text(text: str, config: TokenizerConfig | None = None) -> list[str]:
    """Code-aware tokenizer preserving exact symbols and emitting camelCase/snake_case sub-tokens.

    Example:
      `AuthService.rotate_refresh_token` ->
      `['authservice', 'auth', 'service', 'rotate_refresh_token', 'rotate', 'refresh', 'token']`
    """
    cfg = config or TokenizerConfig()
    if not text:
        return []

    tokens: list[str] = []
    for match in _RAW_TOKEN_RE.finditer(text):
        raw = match.group(0)
        normalized = raw.lower() if cfg.lowercase else raw
        if cfg.preserve_exact_identifiers and len(normalized) >= cfg.min_token_length:
            tokens.append(normalized)

        # Split snake_case parts first, then camelCase/PascalCase inside each part
        snake_parts = raw.split("_") if cfg.split_snake_case else [raw]
        sub_parts: list[str] = []
        for sp in snake_parts:
            if not sp:
                continue
            if cfg.split_camel_case:
                sub_parts.extend(_CAMEL_SPLIT_RE.split(sp))
            else:
                sub_parts.append(sp)

        for sub in sub_parts:
            sub_norm = sub.lower() if cfg.lowercase else sub
            if len(sub_norm) < cfg.min_token_length:
                continue
            if cfg.preserve_exact_identifiers and sub_norm == normalized:
                continue
            tokens.append(sub_norm)

    return tokens


def _matches_filters(
    doc_meta: dict[str, Any],
    *,
    branch: str | None = None,
    languages: Sequence[str] | None = None,
    files: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> bool:
    if branch and doc_meta.get("branch") != branch:
        return False
    if languages:
        allowed_langs = {lang.lower() for lang in languages}
        if str(doc_meta.get("language", "")).lower() not in allowed_langs:
            return False
    file_path = str(doc_meta.get("file_path", ""))
    if files and file_path not in set(files):
        return False
    if path_prefix and not file_path.startswith(path_prefix):
        return False
    return True


def build_and_publish_bm25_index(
    *,
    base_dir: Path,
    repository_id: str,
    commit_sha: str | None,
    chunk_index_version: str,
    bm25_index_version: str,
    documents: Sequence[BM25Document],
    tokenizer_config: TokenizerConfig | None = None,
) -> BM25PublishResult:
    """Build a versioned bm25s index in a staging directory and atomically publish it."""
    cfg = tokenizer_config or TokenizerConfig()
    bm25_root = (base_dir / "bm25s").resolve()
    bm25_root.mkdir(parents=True, exist_ok=True)

    staging_dir = bm25_root / f".staging-{bm25_index_version}"
    live_dir = bm25_root / bm25_index_version

    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        doc_records: list[dict[str, Any]] = []
        tokenized_corpus: list[list[str]] = []

        for doc in documents:
            toks = tokenize_code_text(doc.text, cfg)
            # bm25s requires non-empty token lists; keep a harmless placeholder if empty
            tokenized_corpus.append(toks if toks else ["_empty_"])
            doc_records.append(
                {
                    "chunk_id": doc.chunk_id,
                    "file_path": doc.file_path,
                    "branch": doc.branch,
                    "language": doc.language,
                    "symbol_name": doc.symbol_name,
                }
            )

        manifest = {
            "repository_id": repository_id,
            "commit_sha": commit_sha,
            "chunk_index_version": chunk_index_version,
            "bm25_index_version": bm25_index_version,
            "tokenizer_config": cfg.to_dict(),
            "doc_count": len(doc_records),
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }

        if tokenized_corpus:
            retriever = bm25s.BM25()
            retriever.index(tokenized_corpus, show_progress=False)
            retriever.save(str(staging_dir / "index"))

        (staging_dir / "documents.json").write_text(
            json.dumps(doc_records, separators=(",", ":")), encoding="utf-8"
        )
        (staging_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

        # Verify integrity before atomic publish
        loaded_manifest = json.loads((staging_dir / "manifest.json").read_text(encoding="utf-8"))
        loaded_docs = json.loads((staging_dir / "documents.json").read_text(encoding="utf-8"))
        if loaded_manifest.get("doc_count") != len(loaded_docs):
            raise RuntimeError("BM25 staging verification failed: doc_count mismatch.")
        if tokenized_corpus:
            verified = bm25s.BM25.load(str(staging_dir / "index"), load_corpus=False)
            if verified is None:
                raise RuntimeError("BM25 staging verification failed: index unreadable.")

        if live_dir.exists():
            shutil.rmtree(live_dir, ignore_errors=True)
        staging_dir.rename(live_dir)

        evict_bm25_cache(repository_id)
        return BM25PublishResult(
            index_version=bm25_index_version,
            index_dir=str(live_dir),
            doc_count=len(doc_records),
            commit_sha=commit_sha,
            tokenizer_config=cfg.to_dict(),
        )
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def prune_retired_bm25_versions(*, base_dir: Path, active_version: str) -> None:
    """Remove retired BM25 version directories after a new version is live."""
    bm25_root = (base_dir / "bm25s").resolve()
    if not bm25_root.exists():
        return
    for entry in bm25_root.iterdir():
        if entry.name == active_version:
            continue
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)


@dataclass(slots=True)
class _LoadedBM25Index:
    retriever: bm25s.BM25 | None
    documents: list[dict[str, Any]]
    manifest: dict[str, Any]
    tokenizer_config: TokenizerConfig


_INDEX_CACHE: OrderedDict[tuple[str, str], _LoadedBM25Index] = OrderedDict()
_INDEX_CACHE_MAX = 16
_INDEX_CACHE_LOCK = threading.Lock()


def evict_bm25_cache(repository_id: str | None = None) -> None:
    with _INDEX_CACHE_LOCK:
        if repository_id is None:
            _INDEX_CACHE.clear()
            return
        keys = [key for key in _INDEX_CACHE if key[0] == repository_id]
        for key in keys:
            _INDEX_CACHE.pop(key, None)


def _load_cached_index(
    *, repository_id: str, index_version: str, index_dir: Path
) -> _LoadedBM25Index:
    cache_key = (repository_id, index_version)
    with _INDEX_CACHE_LOCK:
        cached = _INDEX_CACHE.get(cache_key)
        if cached is not None:
            _INDEX_CACHE.move_to_end(cache_key)
            return cached

    manifest_path = index_dir / "manifest.json"
    docs_path = index_dir / "documents.json"
    if not manifest_path.is_file() or not docs_path.is_file():
        raise FileNotFoundError(f"BM25 manifest or documents missing in {index_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    documents = json.loads(docs_path.read_text(encoding="utf-8"))
    raw_tok_cfg = manifest.get("tokenizer_config") or {}
    tok_cfg = TokenizerConfig(
        version=str(raw_tok_cfg.get("version", "code-v1")),
        preserve_exact_identifiers=bool(raw_tok_cfg.get("preserve_exact_identifiers", True)),
        split_camel_case=bool(raw_tok_cfg.get("split_camel_case", True)),
        split_snake_case=bool(raw_tok_cfg.get("split_snake_case", True)),
        lowercase=bool(raw_tok_cfg.get("lowercase", True)),
        min_token_length=int(raw_tok_cfg.get("min_token_length", 2)),
    )

    retriever: bm25s.BM25 | None = None
    if documents:
        idx_path = index_dir / "index"
        if not idx_path.exists():
            raise FileNotFoundError(f"BM25 index binary missing in {index_dir}")
        retriever = bm25s.BM25.load(str(idx_path), load_corpus=False)

    loaded = _LoadedBM25Index(
        retriever=retriever,
        documents=documents,
        manifest=manifest,
        tokenizer_config=tok_cfg,
    )
    with _INDEX_CACHE_LOCK:
        _INDEX_CACHE[cache_key] = loaded
        _INDEX_CACHE.move_to_end(cache_key)
        while len(_INDEX_CACHE) > _INDEX_CACHE_MAX:
            _INDEX_CACHE.popitem(last=False)
    return loaded


def search_bm25_index(
    *,
    repository_id: str,
    index_version: str | None,
    index_dir: str | Path | None,
    query: str,
    top_k: int = 30,
    branch: str | None = None,
    languages: Sequence[str] | None = None,
    files: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> BM25SearchOutcome:
    """Query a versioned bm25s index with metadata filtering and safe fallback."""
    if not index_version or not index_dir:
        return BM25SearchOutcome(
            hits=[],
            index_available=False,
            index_version=index_version,
            fallback_reason="BM25 index has not been built for this repository yet.",
        )

    resolved_dir = Path(index_dir)
    if not resolved_dir.is_dir():
        return BM25SearchOutcome(
            hits=[],
            index_available=False,
            index_version=index_version,
            fallback_reason="BM25 index directory is unavailable on disk.",
        )

    try:
        loaded = _load_cached_index(
            repository_id=repository_id,
            index_version=index_version,
            index_dir=resolved_dir,
        )
    except Exception as exc:
        logger.warning(
            "BM25 index load failed for repo %s version %s: %s",
            repository_id,
            index_version,
            exc.__class__.__name__,
        )
        return BM25SearchOutcome(
            hits=[],
            index_available=False,
            index_version=index_version,
            fallback_reason="BM25 index could not be loaded; fell back safely.",
        )

    if not loaded.documents or loaded.retriever is None:
        return BM25SearchOutcome(hits=[], index_available=True, index_version=index_version)

    query_tokens = tokenize_code_text(query, loaded.tokenizer_config)
    if not query_tokens:
        return BM25SearchOutcome(hits=[], index_available=True, index_version=index_version)

    # Fetch all docs when filters are active (or generous oversample) so filters never starve top_k
    has_filters = bool(branch or languages or files or path_prefix)
    doc_total = len(loaded.documents)
    fetch_k = doc_total if has_filters else min(doc_total, max(top_k * 2, top_k))
    fetch_k = max(1, fetch_k)

    results, scores = loaded.retriever.retrieve([query_tokens], k=fetch_k, show_progress=False)
    doc_indices = results[0]
    doc_scores = scores[0]

    hits: list[BM25SearchHit] = []
    for raw_idx, raw_score in zip(doc_indices, doc_scores, strict=True):
        score_val = float(raw_score)
        if score_val <= 0.0:
            continue
        doc_idx = int(raw_idx)
        if doc_idx < 0 or doc_idx >= doc_total:
            continue
        meta = loaded.documents[doc_idx]
        if not _matches_filters(
            meta,
            branch=branch,
            languages=languages,
            files=files,
            path_prefix=path_prefix,
        ):
            continue
        hits.append(
            BM25SearchHit(
                chunk_id=str(meta["chunk_id"]),
                score=score_val,
                rank=len(hits) + 1,
            )
        )
        if len(hits) >= top_k:
            break

    return BM25SearchOutcome(hits=hits, index_available=True, index_version=index_version)
