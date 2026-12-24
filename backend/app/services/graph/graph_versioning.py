"""Graph revision identification, version compatibility checks, and atomic publication."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.graph import GraphIndexVersion, GraphVersionStatus
from app.models.repository import Repository, RepositoryFile, RepositorySourceType
from app.services.graph.graph_statistics import invalidate_graph_statistics_cache


def compute_repository_source_revision(
    repository: Repository, files: list[RepositoryFile]
) -> str:
    """Compute a deterministic revision key for BOTH GitHub and ZIP repositories.

    - GitHub repositories use their Git `commit_sha` when available.
    - ZIP-uploaded repositories (which have no Git SHA) use a deterministic SHA-256 hash
      over sorted non-excluded `(file_path, content_hash)` pairs.
    """
    if repository.source_type == RepositorySourceType.GITHUB.value and repository.commit_sha:
        return f"git:{repository.commit_sha}"

    hasher = hashlib.sha256()
    for rf in sorted(files, key=lambda f: f.file_path):
        if rf.is_excluded:
            continue
        hasher.update(rf.file_path.encode("utf-8"))
        hasher.update(b":")
        hasher.update((rf.content_hash or "").encode("utf-8"))
        hasher.update(b"\n")
    digest = hasher.hexdigest()[:32]
    if repository.source_type == RepositorySourceType.ZIP.value:
        return f"zip:{digest}"
    if repository.commit_sha:
        return f"rev:{repository.commit_sha[:16]}:{digest[:16]}"
    return f"zip:{digest}"


def generate_graph_version_key() -> str:
    ts = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    return f"graph-{ts}-{uuid4().hex[:8]}"


def get_active_graph_version(
    db: Session, *, repository_id: UUID, workspace_id: UUID
) -> GraphIndexVersion | None:
    return db.scalar(
        select(GraphIndexVersion)
        .where(
            GraphIndexVersion.repository_id == repository_id,
            GraphIndexVersion.workspace_id == workspace_id,
            GraphIndexVersion.is_active.is_(True),
            GraphIndexVersion.build_status == GraphVersionStatus.PUBLISHED.value,
        )
        .order_by(GraphIndexVersion.published_at.desc())
        .limit(1)
    )


def get_compatible_published_graph_version(
    db: Session,
    *,
    repository: Repository,
    current_source_revision: str,
) -> tuple[GraphIndexVersion | None, bool, str | None]:
    """Return `(version, is_stale, stale_reason)` checking revision & chunk-index compatibility.

    Never silently serves an incompatible graph version for RAG expansion:
    - If active version matches `current_source_revision` (and `chunk_index_version` when set),
      returns `(active, False, None)`.
    - If active version is stale, searches for the latest published version matching the
      current source revision; otherwise returns `(active, True, reason)` so callers can
      safely skip graph expansion and warn the user.
    """
    active = get_active_graph_version(
        db, repository_id=repository.id, workspace_id=repository.workspace_id
    )
    if active is None:
        return None, False, None

    if active.source_revision == current_source_revision:
        if (
            repository.current_index_version
            and active.chunk_index_version
            and active.chunk_index_version != repository.current_index_version
        ):
            return (
                active,
                True,
                (
                    f"Active graph version {active.version_key} was built for chunk index "
                    f"{active.chunk_index_version}, while current index is "
                    f"{repository.current_index_version}."
                ),
            )
        return active, False, None

    # Check if an earlier published version matches the exact current revision
    matching = db.scalar(
        select(GraphIndexVersion)
        .where(
            GraphIndexVersion.repository_id == repository.id,
            GraphIndexVersion.workspace_id == repository.workspace_id,
            GraphIndexVersion.source_revision == current_source_revision,
            GraphIndexVersion.build_status.in_(
                [GraphVersionStatus.PUBLISHED.value, GraphVersionStatus.SUPERSEDED.value]
            ),
        )
        .order_by(GraphIndexVersion.published_at.desc())
        .limit(1)
    )
    if matching is not None:
        return matching, False, None

    return (
        active,
        True,
        (
            f"Active graph version {active.version_key} targets revision "
            f"{active.source_revision}, which does not match current revision "
            f"{current_source_revision}."
        ),
    )


def atomically_publish_graph_version(
    db: Session,
    *,
    version: GraphIndexVersion,
) -> GraphIndexVersion:
    """Atomically promote a validated staging version to active without downtime.

    Previous active versions are marked `SUPERSEDED` and deactivated in the same
    transaction so partial/failed builds are never exposed to readers.
    """
    now = datetime.now(UTC)
    db.execute(
        update(GraphIndexVersion)
        .where(
            GraphIndexVersion.repository_id == version.repository_id,
            GraphIndexVersion.id != version.id,
            GraphIndexVersion.is_active.is_(True),
        )
        .values(
            is_active=False,
            build_status=GraphVersionStatus.SUPERSEDED.value,
        )
    )
    version.is_active = True
    version.build_status = GraphVersionStatus.PUBLISHED.value
    version.published_at = now
    db.commit()
    db.refresh(version)
    invalidate_graph_statistics_cache(version.repository_id)
    return version
