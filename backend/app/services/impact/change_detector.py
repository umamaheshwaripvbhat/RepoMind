"""Change detection and normalization for Git diffs, unified patches, and manual selections.

Security invariants:
- Never applies uploaded diffs or executes repository code or Git hooks.
- Rejects path traversal (`..`), absolute paths, NUL bytes, and flag-like Git revisions.
- Enforces file-count and patch-size bounds.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.models.impact import ChangeSourceType, ChangeType
from app.models.parsing import CodeSymbol
from app.models.repository import Repository, RepositoryFile
from app.schemas.impact import (
    MAX_MANUAL_CHANGES,
    MAX_UNIFIED_DIFF_BYTES,
    ChangeSet,
    ChangeSetItem,
    ImpactAnalysisRequest,
)

_SAFE_REV_RE = re.compile(r"^[A-Za-z0-9._/@~^{}-]{1,128}$")
_HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@"
)


def _make_change_id(*parts: str) -> str:
    raw = "|".join(parts)
    return f"chg_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def _sanitize_repo_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    if cleaned.startswith("a/") or cleaned.startswith("b/"):
        cleaned = cleaned[2:]
    if not cleaned or cleaned == "/dev/null":
        raise APIError(
            status_code=422,
            code="INVALID_CHANGE_PATH",
            message=f"Invalid repository path in change set: {path!r}",
        )
    if cleaned.startswith("/") or ".." in cleaned.split("/") or "\x00" in cleaned:
        raise APIError(
            status_code=422,
            code="UNSAFE_CHANGE_PATH",
            message=f"Unsafe file path rejected: {path!r}",
        )
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        raise APIError(
            status_code=422,
            code="INVALID_CHANGE_PATH",
            message=f"Invalid repository path in change set: {path!r}",
        )
    return cleaned


def _validate_git_revision(rev: str) -> str:
    cleaned = rev.strip()
    if not cleaned or cleaned.startswith("-") or not _SAFE_REV_RE.match(cleaned):
        raise APIError(
            status_code=422,
            code="INVALID_GIT_REVISION",
            message=f"Invalid Git revision specifier: {rev!r}",
        )
    return cleaned


def parse_unified_diff(diff_text: str) -> list[dict[str, object]]:
    """Parse a unified diff safely without applying it or executing any code."""
    encoded = diff_text.encode("utf-8")
    if len(encoded) > MAX_UNIFIED_DIFF_BYTES:
        raise APIError(
            status_code=422,
            code="DIFF_TOO_LARGE",
            message=f"Unified diff exceeds maximum allowed size ({MAX_UNIFIED_DIFF_BYTES} bytes).",
        )

    lines = diff_text.splitlines()
    entries: list[dict[str, object]] = []
    current: dict[str, object] | None = None

    for raw_line in lines:
        if raw_line.startswith("diff --git "):
            if current is not None:
                entries.append(current)
            current = {
                "old_path": None,
                "new_path": None,
                "change_type": ChangeType.MODIFIED,
                "hunks": [],
            }
            continue

        if raw_line.startswith("--- "):
            if current is None:
                current = {
                    "old_path": None,
                    "new_path": None,
                    "change_type": ChangeType.MODIFIED,
                    "hunks": [],
                }
            old_raw = raw_line[4:].split("\t", 1)[0].strip()
            if old_raw == "/dev/null":
                current["old_path"] = None
                current["change_type"] = ChangeType.ADDED
            else:
                current["old_path"] = _sanitize_repo_path(old_raw)
            continue

        if raw_line.startswith("+++ "):
            if current is None:
                raise APIError(
                    status_code=422,
                    code="MALFORMED_UNIFIED_DIFF",
                    message="Malformed unified diff: found '+++' header without '---' header.",
                )
            new_raw = raw_line[4:].split("\t", 1)[0].strip()
            if new_raw == "/dev/null":
                current["new_path"] = None
                current["change_type"] = ChangeType.DELETED
            else:
                sanitized_new = _sanitize_repo_path(new_raw)
                current["new_path"] = sanitized_new
                if current["old_path"] and current["old_path"] != sanitized_new:
                    current["change_type"] = ChangeType.RENAMED
            continue

        m = _HUNK_HEADER_RE.match(raw_line)
        if m and current is not None:
            old_start = int(m.group(1))
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_count = int(m.group(4)) if m.group(4) is not None else 1
            hunks = current["hunks"]
            assert isinstance(hunks, list)
            hunks.append(
                {
                    "old_start": old_start,
                    "old_end": old_start + max(0, old_count - 1),
                    "new_start": new_start,
                    "new_end": new_start + max(0, new_count - 1),
                }
            )

    if current is not None:
        entries.append(current)

    valid_entries = [e for e in entries if e.get("new_path") or e.get("old_path")]
    if not valid_entries:
        raise APIError(
            status_code=422,
            code="EMPTY_OR_UNSUPPORTED_DIFF",
            message="No valid file diffs (---/+++ headers) were found in the supplied patch.",
        )
    if len(valid_entries) > MAX_MANUAL_CHANGES:
        raise APIError(
            status_code=422,
            code="TOO_MANY_CHANGED_FILES",
            message=(
                f"Diff touches {len(valid_entries)} files; "
                f"maximum allowed is {MAX_MANUAL_CHANGES}."
            ),
        )
    return valid_entries


def _detect_git_diff_entries(
    repo: Repository, *, base_revision: str, target_revision: str
) -> tuple[list[dict[str, object]], list[str]]:
    """Run safe, read-only local `git diff` against a cloned Git repository."""
    base_rev = _validate_git_revision(base_revision)
    target_rev = _validate_git_revision(target_revision)
    warnings: list[str] = []

    if not repo.storage_path:
        raise APIError(
            status_code=422,
            code="GIT_HISTORY_UNAVAILABLE",
            message="Repository has no local Git checkout available for revision comparison.",
        )

    git_dir = Path(repo.storage_path) / "repo"
    if not (git_dir / ".git").exists():
        raise APIError(
            status_code=422,
            code="GIT_HISTORY_UNAVAILABLE",
            message=(
                "Git revision comparison requires a Git-backed repository with local commit "
                "history. For ZIP uploads, use manual_selection or unified_diff."
            ),
        )

    for label, rev in (("base_revision", base_rev), ("target_revision", target_rev)):
        verify = subprocess.run(
            ["git", "-C", str(git_dir), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if verify.returncode != 0:
            raise APIError(
                status_code=422,
                code="INVALID_GIT_REVISION",
                message=f"Git {label} {rev!r} does not exist in this repository checkout.",
            )

    name_status = subprocess.run(
        [
            "git",
            "-C",
            str(git_dir),
            "diff",
            "--name-status",
            "-M",
            "--no-ext-diff",
            f"{base_rev}..{target_rev}",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if name_status.returncode != 0:
        raise APIError(
            status_code=422,
            code="GIT_DIFF_FAILED",
            message="Unable to compute Git diff between the specified revisions.",
        )

    diff_u0 = subprocess.run(
        [
            "git",
            "-C",
            str(git_dir),
            "diff",
            "-U0",
            "-M",
            "--no-ext-diff",
            f"{base_rev}..{target_rev}",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    hunks_by_path: dict[str, list[dict[str, int]]] = {}
    if diff_u0.returncode == 0 and diff_u0.stdout.strip():
        try:
            parsed = parse_unified_diff(diff_u0.stdout)
            for item in parsed:
                p = str(item.get("new_path") or item.get("old_path") or "")
                if p:
                    hunks_by_path[p] = list(item.get("hunks") or [])  # type: ignore[arg-type]
        except APIError:
            warnings.append(
                "Diff exceeded inline hunk parsing limit; using file-level change list."
            )

    entries: list[dict[str, object]] = []
    for line in name_status.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        code = parts[0].strip()
        if code.startswith("R") and len(parts) >= 3:
            old_p = _sanitize_repo_path(parts[1])
            new_p = _sanitize_repo_path(parts[2])
            entries.append(
                {
                    "old_path": old_p,
                    "new_path": new_p,
                    "change_type": ChangeType.RENAMED,
                    "hunks": hunks_by_path.get(new_p, []),
                }
            )
        elif code == "A" and len(parts) >= 2:
            new_p = _sanitize_repo_path(parts[1])
            entries.append(
                {
                    "old_path": None,
                    "new_path": new_p,
                    "change_type": ChangeType.ADDED,
                    "hunks": hunks_by_path.get(new_p, []),
                }
            )
        elif code == "D" and len(parts) >= 2:
            old_p = _sanitize_repo_path(parts[1])
            entries.append(
                {
                    "old_path": old_p,
                    "new_path": None,
                    "change_type": ChangeType.DELETED,
                    "hunks": hunks_by_path.get(old_p, []),
                }
            )
        elif len(parts) >= 2:
            mod_p = _sanitize_repo_path(parts[1])
            entries.append(
                {
                    "old_path": mod_p,
                    "new_path": mod_p,
                    "change_type": ChangeType.MODIFIED,
                    "hunks": hunks_by_path.get(mod_p, []),
                }
            )

    if len(entries) > MAX_MANUAL_CHANGES:
        warnings.append(
            f"Git diff touched {len(entries)} files; bounded to first {MAX_MANUAL_CHANGES} files."
        )
        entries = entries[:MAX_MANUAL_CHANGES]

    return entries, warnings


def build_normalized_change_set(
    db: Session,
    *,
    repository: Repository,
    request: ImpactAnalysisRequest,
    created_by: UUID | None,
) -> tuple[ChangeSet, list[str]]:
    """Detect and normalize changes from git_diff, manual_selection, or unified_diff."""
    warnings: list[str] = []

    files_by_path: dict[str, RepositoryFile] = {
        rf.file_path: rf
        for rf in db.scalars(
            select(RepositoryFile).where(
                RepositoryFile.repository_id == repository.id,
            )
        ).all()
    }
    files_by_id: dict[UUID, RepositoryFile] = {rf.id: rf for rf in files_by_path.values()}

    symbols_by_id: dict[UUID, CodeSymbol] = {}
    symbols_by_file_id: dict[UUID, list[CodeSymbol]] = {}
    if repository.current_index_version:
        all_syms = list(
            db.scalars(
                select(CodeSymbol).where(
                    CodeSymbol.repository_id == repository.id,
                    CodeSymbol.workspace_id == repository.workspace_id,
                    CodeSymbol.index_version == repository.current_index_version,
                )
            ).all()
        )
        for sym in all_syms:
            symbols_by_id[sym.id] = sym
            symbols_by_file_id.setdefault(sym.file_id, []).append(sym)

    items: list[ChangeSetItem] = []

    if request.source_type == ChangeSourceType.MANUAL_SELECTION:
        warnings.append(
            "Analysis uses a manually supplied change set (not a full Git revision diff)."
        )
        for idx, mc in enumerate(request.manual_changes):
            rf = files_by_id.get(mc.file_id) if mc.file_id else files_by_path.get(mc.file_path)
            sym = symbols_by_id.get(mc.symbol_id) if mc.symbol_id else None
            if sym is None and rf is not None and mc.qualified_symbol_name:
                for candidate in symbols_by_file_id.get(rf.id, []):
                    if candidate.qualified_name == mc.qualified_symbol_name:
                        sym = candidate
                        break
            if sym is None and rf is not None and mc.symbol_name:
                matches = [
                    c for c in symbols_by_file_id.get(rf.id, []) if c.symbol_name == mc.symbol_name
                ]
                if len(matches) == 1:
                    sym = matches[0]
                elif len(matches) > 1:
                    warnings.append(
                        f"Symbol name '{mc.symbol_name}' in '{mc.file_path}' is ambiguous "
                        f"({len(matches)} matches); specify qualified_symbol_name or symbol_id."
                    )

            resolved_path = rf.file_path if rf else mc.file_path
            old_path = None if mc.change_type == ChangeType.ADDED else resolved_path
            new_path = None if mc.change_type == ChangeType.DELETED else resolved_path

            items.append(
                ChangeSetItem(
                    change_id=_make_change_id(
                        str(repository.id),
                        "manual",
                        str(idx),
                        mc.file_path,
                        str(sym.id if sym else mc.qualified_symbol_name or ""),
                    ),
                    file_id=rf.id if rf else mc.file_id,
                    old_file_path=old_path,
                    new_file_path=new_path,
                    change_type=mc.change_type,
                    language=rf.language if rf else None,
                    symbol_id=sym.id if sym else mc.symbol_id,
                    qualified_symbol_name=(
                        sym.qualified_name if sym else mc.qualified_symbol_name
                    ),
                    symbol_type=sym.symbol_type if sym else None,
                    new_start_line=mc.start_line or (sym.start_line if sym else None),
                    new_end_line=mc.end_line or (sym.end_line if sym else None),
                    metadata={
                        "input_mode": "manual_selection",
                        "requested_symbol_name": mc.symbol_name,
                    },
                )
            )
    else:
        if request.source_type == ChangeSourceType.GIT_DIFF:
            assert request.base_revision and request.target_revision
            raw_entries, git_warnings = _detect_git_diff_entries(
                repository,
                base_revision=request.base_revision,
                target_revision=request.target_revision,
            )
            warnings.extend(git_warnings)
        else:
            assert request.unified_diff is not None
            raw_entries = parse_unified_diff(request.unified_diff)
            warnings.append(
                "Analysis uses an uploaded unified diff "
                "(patch was parsed statically and never applied)."
            )

        for idx, entry in enumerate(raw_entries):
            new_path = str(entry["new_path"]) if entry.get("new_path") else None
            old_path = str(entry["old_path"]) if entry.get("old_path") else None
            change_type = ChangeType(str(entry["change_type"]))
            lookup_path = new_path or old_path or ""
            hunks: list[dict[str, int]] = list(entry.get("hunks") or [])  # type: ignore[arg-type]
            rf = files_by_path.get(lookup_path)

            # Match changed line ranges against parsed AST symbols in this file
            matched_symbols: list[CodeSymbol] = []
            if rf is not None and hunks:
                for sym in symbols_by_file_id.get(rf.id, []):
                    for h in hunks:
                        h_start = h["new_start"]
                        h_end = max(h_start, h["new_end"])
                        if sym.start_line <= h_end and sym.end_line >= h_start:
                            matched_symbols.append(sym)
                            break

            if matched_symbols:
                for sym in matched_symbols:
                    items.append(
                        ChangeSetItem(
                            change_id=_make_change_id(
                                str(repository.id),
                                request.source_type.value,
                                str(idx),
                                lookup_path,
                                str(sym.id),
                            ),
                            file_id=rf.id if rf else None,
                            old_file_path=old_path,
                            new_file_path=new_path,
                            change_type=change_type,
                            language=rf.language if rf else None,
                            symbol_id=sym.id,
                            qualified_symbol_name=sym.qualified_name,
                            symbol_type=sym.symbol_type,
                            old_start_line=(
                                max(1, hunks[0]["old_start"]) if hunks else None
                            ),
                            old_end_line=(
                                max(1, hunks[-1]["old_end"]) if hunks else None
                            ),
                            new_start_line=sym.start_line,
                            new_end_line=sym.end_line,
                            metadata={"hunks": hunks, "signature": sym.signature},
                        )
                    )
            else:
                items.append(
                    ChangeSetItem(
                        change_id=_make_change_id(
                            str(repository.id),
                            request.source_type.value,
                            str(idx),
                            lookup_path,
                            change_type.value,
                        ),
                        file_id=rf.id if rf else None,
                        old_file_path=old_path,
                        new_file_path=new_path,
                        change_type=change_type,
                        language=rf.language if rf else None,
                        old_start_line=max(1, hunks[0]["old_start"]) if hunks else None,
                        old_end_line=max(1, hunks[-1]["old_end"]) if hunks else None,
                        new_start_line=max(1, hunks[0]["new_start"]) if hunks else None,
                        new_end_line=max(1, hunks[-1]["new_end"]) if hunks else None,
                        metadata={"hunks": hunks},
                    )
                )

    distinct_files = {
        p for item in items for p in (item.new_file_path or item.old_file_path,) if p
    }
    distinct_symbols = {
        item.qualified_symbol_name or str(item.symbol_id)
        for item in items
        if item.qualified_symbol_name or item.symbol_id
    }
    cs_id = _make_change_id(
        str(repository.id),
        request.source_type.value,
        request.base_revision or "",
        request.target_revision or "",
        ",".join(sorted(i.change_id for i in items)),
    )

    change_set = ChangeSet(
        id=cs_id,
        repository_id=repository.id,
        workspace_id=repository.workspace_id,
        source_type=request.source_type,
        base_revision=request.base_revision,
        target_revision=request.target_revision or repository.commit_sha,
        changes=items,
        changed_file_count=len(distinct_files),
        changed_symbol_count=len(distinct_symbols),
        created_by=created_by,
        created_at=datetime.now(UTC),
    )
    return change_set, warnings
