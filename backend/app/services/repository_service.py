"""Repository management, ingestion orchestration, secret-finding review, and cleanup."""

from __future__ import annotations

import logging
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.core.secret_scanner import redact_secrets_in_text, scan_and_sanitize_repository
from app.core.security import decrypt_secret
from app.models.repository import (
    TERMINAL_JOB_STATES,
    IndexingJob,
    JobState,
    ParserType,
    ParseStatus,
    Repository,
    RepositoryFile,
    RepositorySourceType,
    RepositoryStatus,
    SecretAction,
    SecretScanFinding,
    SecretSeverity,
)
from app.models.user import GitHubConnectionStatus, User
from app.models.workspace import WorkspaceRole
from app.schemas.repository import (
    IndexingJobResponse,
    RepositoryCreateResponse,
    RepositoryDetailResponse,
    RepositoryFileItem,
    RepositorySummary,
    SecretFindingItem,
)
from app.services.github_service import (
    clone_github_repository,
    validate_github_repository_access,
    validate_github_url,
)
from app.services.job_events import (
    clear_job_cancel,
    is_job_cancelled_in_redis,
    publish_job_event,
    request_job_cancel,
)
from app.services.workspace_service import get_membership_or_404
from app.services.zip_service import extract_zip_safely, save_and_validate_zip_upload

logger = logging.getLogger(__name__)


class JobCancelledError(Exception):
    """Raised internally when cooperative cancellation is detected during ingestion."""


class TransientIngestionError(Exception):
    """Raised on retryable network/IO failures so Celery can retry with backoff."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _safe_repo_dir(repo_id: UUID, settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    base = Path(cfg.repo_workspace_dir).resolve()
    target = (base / str(repo_id)).resolve()
    if not target.is_relative_to(base):
        raise ValueError("Resolved repository storage path escapes workspace root.")
    return target


def _sanitize_public_error(exc: Exception) -> str:
    """Produce a safe, user-facing error message with zero secrets, paths, or stack traces."""
    if isinstance(exc, (ValueError, TimeoutError, RuntimeError)):
        raw = str(exc).splitlines()[0].strip() if str(exc) else ""
        redacted = redact_secrets_in_text(raw)
        # Strip any accidental local filesystem paths
        if "/data/repos/" in redacted or "/tmp/" in redacted or "/private/var/" in redacted:
            return "Repository ingestion failed due to a storage or archive error."
        return redacted[:260] or "Repository ingestion failed."
    return "Repository ingestion failed due to an unexpected internal error."


def to_job_response(job: IndexingJob) -> IndexingJobResponse:
    return IndexingJobResponse(
        id=job.id,
        repository_id=job.repository_id,
        workspace_id=job.workspace_id,
        state=JobState(job.state),
        progress_pct=job.progress_pct,
        files_discovered=job.files_discovered,
        files_scanned=job.files_scanned,
        retry_count=job.retry_count,
        max_retries=job.max_retries,
        error_code=job.error_code,
        error_message=job.error_message,
        started_at=job.started_at,
        completed_at=job.completed_at,
        cancelled_at=job.cancelled_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def to_repo_summary(
    repo: Repository, *, latest_job: IndexingJob | None = None
) -> RepositorySummary:
    return RepositorySummary(
        id=repo.id,
        workspace_id=repo.workspace_id,
        name=repo.name,
        source_type=RepositorySourceType(repo.source_type),
        source_url=repo.source_url,
        branch=repo.branch,
        commit_sha=repo.commit_sha,
        status=RepositoryStatus(repo.status),
        file_count=repo.file_count,
        total_size_bytes=repo.total_size_bytes,
        language_stats=repo.language_stats or {},
        secrets_findings_count=repo.secrets_findings_count,
        secrets_redacted_count=repo.secrets_redacted_count,
        current_index_version=repo.current_index_version,
        symbol_count=repo.symbol_count,
        chunk_count=repo.chunk_count,
        parsing_error_count=repo.parsing_error_count,
        embedding_model=repo.embedding_model,
        embedding_model_version=repo.embedding_model_version,
        embedding_dim=repo.embedding_dim,
        vector_index_version=repo.vector_index_version,
        embedded_chunk_count=repo.embedded_chunk_count,
        bm25_index_version=repo.bm25_index_version,
        last_ingested_at=repo.last_ingested_at,
        last_parsed_at=repo.last_parsed_at,
        last_indexed_at=repo.last_indexed_at,
        created_at=repo.created_at,
        updated_at=repo.updated_at,
        latest_job=to_job_response(latest_job) if latest_job else None,
    )


def to_finding_item(finding: SecretScanFinding) -> SecretFindingItem:
    raw_action = finding.action_taken
    if raw_action == "file_excluded":
        resolved_action = SecretAction.EXCLUDED
    else:
        resolved_action = SecretAction(raw_action)
    return SecretFindingItem(
        id=finding.id,
        repository_id=finding.repository_id,
        job_id=finding.job_id,
        file_path=finding.file_path,
        line_number=finding.line_number,
        rule_id=finding.rule_id,
        category=finding.category,
        severity=SecretSeverity(finding.severity),
        scanner=finding.scanner,
        secret_fingerprint=finding.secret_fingerprint,
        redacted_preview=finding.redacted_preview,
        action_taken=resolved_action,
        remediation=finding.remediation,
        is_false_positive=finding.is_false_positive,
        false_positive_reason=finding.false_positive_reason,
        reviewed_by_user_id=finding.reviewed_by_user_id,
        reviewed_at=finding.reviewed_at,
        created_at=finding.created_at,
    )


def _latest_job_for_repo(db: Session, repo_id: UUID) -> IndexingJob | None:
    return db.scalar(
        select(IndexingJob)
        .where(IndexingJob.repository_id == repo_id)
        .order_by(IndexingJob.created_at.desc())
        .limit(1)
    )


def get_repository_for_user(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> Repository:
    """Resolve repository and verify workspace membership + role on the backend."""
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="REPOSITORY_NOT_FOUND",
            message="Repository not found.",
        )
    # Raises 404 for non-members (preventing ID enumeration) or 403 for insufficient role
    get_membership_or_404(
        db,
        workspace_id=repo.workspace_id,
        user_id=user_id,
        min_role=min_role,
    )
    return repo


def get_job_for_user(
    db: Session,
    *,
    job_id: UUID,
    user_id: UUID,
    min_role: WorkspaceRole = WorkspaceRole.VIEWER,
) -> IndexingJob:
    job = db.get(IndexingJob, job_id)
    if job is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="JOB_NOT_FOUND",
            message="Ingestion job not found.",
        )
    get_membership_or_404(
        db,
        workspace_id=job.workspace_id,
        user_id=user_id,
        min_role=min_role,
    )
    return job


def _has_active_job(db: Session, repo_id: UUID) -> IndexingJob | None:
    terminal_values = [state.value for state in TERMINAL_JOB_STATES]
    return db.scalar(
        select(IndexingJob)
        .where(
            IndexingJob.repository_id == repo_id,
            IndexingJob.state.notin_(terminal_values),
        )
        .order_by(IndexingJob.created_at.desc())
        .limit(1)
    )


def _dispatch_ingestion_task(job_id: UUID) -> str | None:
    """Enqueue Celery ingestion task; isolated helper so tests can override cleanly."""
    from app.workers.tasks import ingest_repository_task

    try:
        async_result = ingest_repository_task.apply_async(
            args=[str(job_id)],
            queue="indexing",
        )
        return str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery ingestion task: %s", exc.__class__.__name__)
        return None


def _dispatch_cleanup_task(storage_path: str) -> None:
    from app.workers.tasks import cleanup_repository_storage_task

    try:
        cleanup_repository_storage_task.apply_async(args=[storage_path], queue="default")
    except Exception as exc:
        logger.debug("Deferred disk cleanup enqueue skipped: %s", exc.__class__.__name__)


def connect_github_repository(
    db: Session,
    *,
    user: User,
    workspace_id: UUID,
    url: str,
    branch: str | None = None,
    name: str | None = None,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> RepositoryCreateResponse:
    """Validate GitHub repository access, persist repo + job, and enqueue ingestion."""
    cfg = settings or get_settings()
    get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )

    owner, repo_name, canonical_url = validate_github_url(url)
    github_pat: str | None = None
    if user.github_pat_encrypted and user.github_connection_status != (
        GitHubConnectionStatus.EXPIRED.value
    ):
        try:
            github_pat = decrypt_secret(user.github_pat_encrypted, settings=cfg)
        except Exception:
            github_pat = None

    validated, pat_expired = validate_github_repository_access(
        owner=owner,
        repo=repo_name,
        requested_branch=branch,
        github_pat=github_pat,
        settings=cfg,
    )
    if pat_expired:
        user.github_connection_status = GitHubConnectionStatus.EXPIRED.value
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="GITHUB_TOKEN_EXPIRED",
            message=(
                "Your stored GitHub token was rejected or expired. Please reconnect "
                "GitHub in Account Settings and try again."
            ),
        )

    normalized_key = f"github:{validated.owner.lower()}/{validated.repo.lower()}@{validated.branch}"
    existing = db.scalar(
        select(Repository).where(
            Repository.workspace_id == workspace_id,
            Repository.normalized_source_key == normalized_key,
        )
    )
    if existing is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_REPOSITORY",
            message=(
                f"{validated.owner}/{validated.repo} ({validated.branch}) is already connected "
                "to this workspace."
            ),
            details={"repository_id": str(existing.id)},
        )

    repo_id = uuid4()
    storage_dir = _safe_repo_dir(repo_id, cfg)
    display_name = name or f"{validated.owner}/{validated.repo}"

    repository = Repository(
        id=repo_id,
        workspace_id=workspace_id,
        created_by_user_id=user.id,
        name=display_name[:150],
        source_type=RepositorySourceType.GITHUB.value,
        source_url=canonical_url,
        normalized_source_key=normalized_key,
        branch=validated.branch,
        storage_path=str(storage_dir),
        status=RepositoryStatus.QUEUED.value,
    )
    db.add(repository)
    db.flush()

    job = IndexingJob(
        repository_id=repository.id,
        workspace_id=workspace_id,
        triggered_by_user_id=user.id,
        idempotency_key=f"ingest:{repository.id}:{uuid4().hex[:12]}",
        state=JobState.QUEUED.value,
        progress_pct=0,
        metadata_json={"source_type": "github", "branch": validated.branch},
    )
    db.add(job)
    db.commit()
    db.refresh(repository)
    db.refresh(job)

    publish_job_event(
        job_id=job.id,
        repository_id=repository.id,
        state=JobState.QUEUED.value,
        progress_pct=0,
        message="GitHub ingestion queued.",
    )

    dispatcher = dispatch_task or _dispatch_ingestion_task
    task_id = dispatcher(job.id)
    if task_id:
        job.celery_task_id = task_id
        db.commit()
        db.refresh(job)

    return RepositoryCreateResponse(
        repository=to_repo_summary(repository, latest_job=job),
        job=to_job_response(job),
    )


def upload_zip_repository(
    db: Session,
    *,
    user: User,
    workspace_id: UUID,
    upload_file: UploadFile,
    name: str | None = None,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> RepositoryCreateResponse:
    """Validate and stage uploaded ZIP archive, create repository + job, and enqueue ingestion."""
    cfg = settings or get_settings()
    get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )

    repo_id = uuid4()
    storage_dir = _safe_repo_dir(repo_id, cfg)
    staged_zip = storage_dir / "uploads" / "archive.zip"

    byte_size, sha256_hex = save_and_validate_zip_upload(
        upload_file=upload_file,
        dest_zip_path=staged_zip,
        settings=cfg,
    )

    normalized_key = f"zip:{sha256_hex}"
    existing = db.scalar(
        select(Repository).where(
            Repository.workspace_id == workspace_id,
            Repository.normalized_source_key == normalized_key,
        )
    )
    if existing is not None:
        shutil.rmtree(storage_dir, ignore_errors=True)
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_REPOSITORY",
            message="An identical ZIP archive is already uploaded in this workspace.",
            details={"repository_id": str(existing.id)},
        )

    raw_stem = Path(upload_file.filename or "uploaded-repository.zip").stem
    cleaned_name = (name or raw_stem or "Uploaded Repository").strip()[:150]
    if len(cleaned_name) < 2:
        cleaned_name = "Uploaded Repository"

    repository = Repository(
        id=repo_id,
        workspace_id=workspace_id,
        created_by_user_id=user.id,
        name=cleaned_name,
        source_type=RepositorySourceType.ZIP.value,
        source_url=None,
        normalized_source_key=normalized_key,
        branch="upload",
        commit_sha=sha256_hex,
        storage_path=str(storage_dir),
        status=RepositoryStatus.QUEUED.value,
        total_size_bytes=byte_size,
    )
    db.add(repository)
    db.flush()

    job = IndexingJob(
        repository_id=repository.id,
        workspace_id=workspace_id,
        triggered_by_user_id=user.id,
        idempotency_key=f"ingest:{repository.id}:{uuid4().hex[:12]}",
        state=JobState.QUEUED.value,
        progress_pct=0,
        metadata_json={"source_type": "zip", "archive_path": str(staged_zip)},
    )
    db.add(job)
    db.commit()
    db.refresh(repository)
    db.refresh(job)

    publish_job_event(
        job_id=job.id,
        repository_id=repository.id,
        state=JobState.QUEUED.value,
        progress_pct=0,
        message="ZIP upload staged; ingestion queued.",
    )

    dispatcher = dispatch_task or _dispatch_ingestion_task
    task_id = dispatcher(job.id)
    if task_id:
        job.celery_task_id = task_id
        db.commit()
        db.refresh(job)

    return RepositoryCreateResponse(
        repository=to_repo_summary(repository, latest_job=job),
        job=to_job_response(job),
    )


def list_workspace_repositories(
    db: Session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    status_filter: str | None = None,
    query: str | None = None,
) -> list[RepositorySummary]:
    get_membership_or_404(
        db, workspace_id=workspace_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    stmt = select(Repository).where(Repository.workspace_id == workspace_id)
    if status_filter:
        stmt = stmt.where(Repository.status == status_filter)
    if query:
        stmt = stmt.where(Repository.name.ilike(f"%{query.strip()}%"))
    stmt = stmt.order_by(Repository.created_at.desc())

    repos = list(db.scalars(stmt).all())
    return [to_repo_summary(repo, latest_job=_latest_job_for_repo(db, repo.id)) for repo in repos]


def get_repository_detail(
    db: Session, *, repo_id: UUID, user_id: UUID
) -> RepositoryDetailResponse:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    jobs = list(
        db.scalars(
            select(IndexingJob)
            .where(IndexingJob.repository_id == repo.id)
            .order_by(IndexingJob.created_at.desc())
            .limit(20)
        ).all()
    )
    active_findings = int(
        db.scalar(
            select(func.count(SecretScanFinding.id)).where(
                SecretScanFinding.repository_id == repo.id,
                SecretScanFinding.is_false_positive.is_(False),
            )
        )
        or 0
    )
    fp_findings = int(
        db.scalar(
            select(func.count(SecretScanFinding.id)).where(
                SecretScanFinding.repository_id == repo.id,
                SecretScanFinding.is_false_positive.is_(True),
            )
        )
        or 0
    )

    summary = to_repo_summary(repo, latest_job=jobs[0] if jobs else None)
    return RepositoryDetailResponse(
        **summary.model_dump(),
        jobs=[to_job_response(job) for job in jobs],
        active_findings_count=active_findings,
        false_positive_findings_count=fp_findings,
    )


def rename_repository(
    db: Session, *, repo_id: UUID, user_id: UUID, new_name: str
) -> RepositorySummary:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.ADMIN
    )
    repo.name = new_name
    db.commit()
    db.refresh(repo)
    return to_repo_summary(repo, latest_job=_latest_job_for_repo(db, repo.id))


def remove_repository_storage(storage_path: str, settings: Settings | None = None) -> None:
    """Safely delete repository files on disk if and only if inside REPO_WORKSPACE_DIR."""
    cfg = settings or get_settings()
    base = Path(cfg.repo_workspace_dir).resolve()
    target = Path(storage_path).resolve()
    if target == base or not target.is_relative_to(base):
        logger.warning("Refusing to delete path outside workspace root: %s", storage_path)
        return
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def delete_repository(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    settings: Settings | None = None,
) -> None:
    """Delete repository (OWNER only), cancel active jobs, cascade DB rows, and wipe disk."""
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.OWNER
    )
    active_job = _has_active_job(db, repo.id)
    if active_job is not None:
        request_job_cancel(active_job.id)

    storage_path = repo.storage_path
    repo_id_str = str(repo.id)

    from sqlalchemy import delete as sql_delete

    from app.models.chat import (
        ChatCitation,
        ChatFeedback,
        ChatMessage,
        ChatRun,
        ChatRunEventMetadata,
        ChatRunMetrics,
        Conversation,
    )
    from app.models.impact import (
        ChangeImpactAnalysis,
        ChangeImpactApiEndpoint,
        ChangeImpactItem,
        ChangeImpactTestRecommendation,
    )
    from app.models.parsing import (
        CodeChunk,
        CodeSymbol,
        FileImport,
        IndexBuildMetadata,
        ParsingJobMetadata,
        SymbolRelationship,
    )
    from app.services.graph.graph_storage import delete_repository_graph_data

    # Clean up Stage 7 impact rows, Stage 6 graph rows, Stage 5 chat rows, and Stage 3/4 rows
    db.execute(
        sql_delete(ChangeImpactApiEndpoint).where(
            ChangeImpactApiEndpoint.repository_id == repo.id
        )
    )
    db.execute(
        sql_delete(ChangeImpactTestRecommendation).where(
            ChangeImpactTestRecommendation.repository_id == repo.id
        )
    )
    db.execute(sql_delete(ChangeImpactItem).where(ChangeImpactItem.repository_id == repo.id))
    db.execute(
        sql_delete(ChangeImpactAnalysis).where(ChangeImpactAnalysis.repository_id == repo.id)
    )
    delete_repository_graph_data(db, repository_id=repo.id)

    conv_ids = list(
        db.scalars(select(Conversation.id).where(Conversation.repository_id == repo.id)).all()
    )
    run_ids = list(db.scalars(select(ChatRun.id).where(ChatRun.repository_id == repo.id)).all())
    if conv_ids:
        db.execute(sql_delete(ChatFeedback).where(ChatFeedback.conversation_id.in_(conv_ids)))
    db.execute(sql_delete(ChatCitation).where(ChatCitation.repository_id == repo.id))
    db.execute(sql_delete(ChatRunMetrics).where(ChatRunMetrics.repository_id == repo.id))
    if run_ids:
        db.execute(
            sql_delete(ChatRunEventMetadata).where(ChatRunEventMetadata.run_id.in_(run_ids))
        )
    for r in db.scalars(select(ChatRun).where(ChatRun.repository_id == repo.id)).all():
        r.user_message_id = None
        r.assistant_message_id = None
    db.flush()
    db.execute(sql_delete(ChatMessage).where(ChatMessage.repository_id == repo.id))
    db.execute(sql_delete(ChatRun).where(ChatRun.repository_id == repo.id))
    db.execute(sql_delete(Conversation).where(Conversation.repository_id == repo.id))

    db.execute(sql_delete(CodeChunk).where(CodeChunk.repository_id == repo.id))
    db.execute(sql_delete(SymbolRelationship).where(SymbolRelationship.repository_id == repo.id))
    db.execute(sql_delete(FileImport).where(FileImport.repository_id == repo.id))
    db.execute(sql_delete(CodeSymbol).where(CodeSymbol.repository_id == repo.id))
    db.execute(sql_delete(ParsingJobMetadata).where(ParsingJobMetadata.repository_id == repo.id))
    db.execute(sql_delete(IndexBuildMetadata).where(IndexBuildMetadata.repository_id == repo.id))

    db.delete(repo)
    db.commit()

    from app.rag.bm25_index import evict_bm25_cache

    evict_bm25_cache(repo_id_str)
    remove_repository_storage(storage_path, settings=settings)
    _dispatch_cleanup_task(storage_path)


def list_repository_files(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    language: str | None = None,
    prefix: str | None = None,
    include_excluded: bool = True,
) -> list[RepositoryFileItem]:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    stmt = select(RepositoryFile).where(RepositoryFile.repository_id == repo.id)
    if language:
        stmt = stmt.where(RepositoryFile.language == language)
    if prefix:
        stmt = stmt.where(RepositoryFile.file_path.startswith(prefix))
    if not include_excluded:
        stmt = stmt.where(RepositoryFile.is_excluded.is_(False))
    stmt = stmt.order_by(RepositoryFile.file_path.asc()).limit(1000)

    files = list(db.scalars(stmt).all())
    return [
        RepositoryFileItem(
            id=f.id,
            file_path=f.file_path,
            branch=f.branch,
            language=f.language,
            content_hash=f.content_hash,
            line_count=f.line_count,
            byte_size=f.byte_size,
            is_excluded=f.is_excluded,
            exclusion_reason=f.exclusion_reason,
            secrets_redacted_count=f.secrets_redacted_count,
            parser_type=ParserType(f.parser_type),
            parse_status=ParseStatus(f.parse_status),
            parse_error=f.parse_error,
            symbol_count=f.symbol_count,
            chunk_count=f.chunk_count,
            created_at=f.created_at,
        )
        for f in files
    ]


def list_secret_findings(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    include_false_positives: bool = True,
) -> list[SecretFindingItem]:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    stmt = select(SecretScanFinding).where(SecretScanFinding.repository_id == repo.id)
    if not include_false_positives:
        stmt = stmt.where(SecretScanFinding.is_false_positive.is_(False))
    stmt = stmt.order_by(SecretScanFinding.created_at.desc())
    return [to_finding_item(item) for item in db.scalars(stmt).all()]


def review_secret_finding(
    db: Session,
    *,
    repo_id: UUID,
    finding_id: UUID,
    actor: User,
    is_false_positive: bool,
    false_positive_reason: str | None = None,
) -> SecretFindingItem:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=actor.id, min_role=WorkspaceRole.ADMIN
    )
    finding = db.scalar(
        select(SecretScanFinding).where(
            SecretScanFinding.id == finding_id,
            SecretScanFinding.repository_id == repo.id,
        )
    )
    if finding is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="FINDING_NOT_FOUND",
            message="Secret scan finding not found.",
        )

    finding.is_false_positive = is_false_positive
    finding.false_positive_reason = (
        (false_positive_reason or "").strip() or None if is_false_positive else None
    )
    if is_false_positive:
        finding.action_taken = SecretAction.IGNORED.value
    else:
        finding.action_taken = (
            SecretAction.EXCLUDED.value
            if finding.rule_id == "sensitive-file-excluded"
            else SecretAction.REDACTED.value
        )
    finding.reviewed_by_user_id = actor.id
    finding.reviewed_at = _utcnow()
    db.commit()
    db.refresh(finding)
    return to_finding_item(finding)


def cancel_ingestion_job(
    db: Session, *, job_id: UUID, user_id: UUID
) -> IndexingJobResponse:
    job = get_job_for_user(db, job_id=job_id, user_id=user_id, min_role=WorkspaceRole.MEMBER)
    if JobState(job.state) in TERMINAL_JOB_STATES:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="JOB_ALREADY_TERMINAL",
            message=f"Job is already in terminal state '{job.state}'.",
        )

    request_job_cancel(job.id)
    now = _utcnow()
    job.cancelled_at = now
    if job.state == JobState.QUEUED.value:
        job.state = JobState.CANCELLED.value
        job.completed_at = now
        repo = db.get(Repository, job.repository_id)
        if repo and repo.status in (
            RepositoryStatus.QUEUED.value,
            RepositoryStatus.INGESTING.value,
        ):
            repo.status = RepositoryStatus.CANCELLED.value
        publish_job_event(
            job_id=job.id,
            repository_id=job.repository_id,
            state=JobState.CANCELLED.value,
            progress_pct=job.progress_pct,
            message="Ingestion job cancelled before execution.",
        )
    else:
        publish_job_event(
            job_id=job.id,
            repository_id=job.repository_id,
            state=job.state,
            progress_pct=job.progress_pct,
            message="Cancellation requested; stopping worker safely...",
        )
    db.commit()
    db.refresh(job)
    return to_job_response(job)


def retry_ingestion_job(
    db: Session,
    *,
    job_id: UUID,
    user: User,
    dispatch_task: Callable[[UUID], str | None] | None = None,
) -> IndexingJobResponse:
    """Create and enqueue a new retry job for a FAILED or CANCELLED ingestion job."""
    previous_job = get_job_for_user(
        db, job_id=job_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )
    if previous_job.state not in (JobState.FAILED.value, JobState.CANCELLED.value):
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="JOB_NOT_RETRYABLE",
            message="Only FAILED or CANCELLED ingestion jobs can be retried.",
        )

    repo = db.get(Repository, previous_job.repository_id)
    if repo is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="REPOSITORY_NOT_FOUND",
            message="Repository not found.",
        )

    active = _has_active_job(db, repo.id)
    if active is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="INGESTION_ALREADY_IN_PROGRESS",
            message="An ingestion job is already running for this repository.",
            details={"active_job_id": str(active.id)},
        )

    job_type = (previous_job.metadata_json or {}).get("job_type")
    is_parse_job = job_type == "parse"
    is_index_job = job_type == "index"

    if not is_parse_job and not is_index_job and repo.source_type == RepositorySourceType.ZIP.value:
        archive_path = Path(repo.storage_path) / "uploads" / "archive.zip"
        if not archive_path.exists():
            raise APIError(
                status_code=status.HTTP_409_CONFLICT,
                code="ZIP_ARCHIVE_EXPIRED",
                message="The original ZIP archive was already cleaned up; please upload it again.",
            )

    new_job = IndexingJob(
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        triggered_by_user_id=user.id,
        idempotency_key=f"retry:{previous_job.id}:{uuid4().hex[:10]}",
        state=JobState.QUEUED.value,
        progress_pct=0,
        retry_count=previous_job.retry_count + 1,
        max_retries=previous_job.max_retries,
        metadata_json=dict(previous_job.metadata_json or {}),
    )
    if is_index_job:
        repo.status = RepositoryStatus.INDEXING.value
    elif is_parse_job:
        repo.status = RepositoryStatus.PARSING.value
    else:
        repo.status = RepositoryStatus.QUEUED.value
    db.add(new_job)
    db.commit()
    db.refresh(new_job)

    publish_job_event(
        job_id=new_job.id,
        repository_id=repo.id,
        state=JobState.QUEUED.value,
        progress_pct=0,
        message=f"Retry #{new_job.retry_count} queued.",
    )

    if dispatch_task is not None:
        task_id = dispatch_task(new_job.id)
    elif is_index_job:
        from app.services.indexing_service import _dispatch_index_task

        task_id = _dispatch_index_task(new_job.id)
    elif is_parse_job:
        from app.services.parsing_service import _dispatch_parse_task

        task_id = _dispatch_parse_task(new_job.id)
    else:
        task_id = _dispatch_ingestion_task(new_job.id)
    if task_id:
        new_job.celery_task_id = task_id
        db.commit()
        db.refresh(new_job)

    return to_job_response(new_job)


def _check_cancel(db: Session, job: IndexingJob) -> None:
    if is_job_cancelled_in_redis(job.id):
        raise JobCancelledError("Cancelled via Redis cooperative flag.")
    db.refresh(job)
    if job.cancelled_at is not None or job.state == JobState.CANCELLED.value:
        raise JobCancelledError("Cancelled via database status.")


def _transition(
    db: Session,
    job: IndexingJob,
    *,
    state: JobState,
    progress_pct: int,
    message: str,
    files_discovered: int | None = None,
    files_scanned: int | None = None,
) -> None:
    job.state = state.value
    job.progress_pct = progress_pct
    if files_discovered is not None:
        job.files_discovered = files_discovered
    if files_scanned is not None:
        job.files_scanned = files_scanned
    db.commit()
    publish_job_event(
        job_id=job.id,
        repository_id=job.repository_id,
        state=state.value,
        progress_pct=progress_pct,
        files_discovered=job.files_discovered,
        files_scanned=job.files_scanned,
        message=message,
    )


def execute_ingestion_job(
    db: Session,
    *,
    job_id: UUID,
    clone_fn=clone_github_repository,
    settings: Settings | None = None,
) -> IndexingJob:
    """Execute the full Stage 2 ingestion workflow inside a Celery worker (or test runner).

    States:
      QUEUED -> FETCHING (GitHub) / EXTRACTING (ZIP) -> SCANNING ->
      INVENTORY_COMPLETE -> READY_FOR_PARSING (or FAILED / CANCELLED)
    """
    cfg = settings or get_settings()
    job = db.get(IndexingJob, job_id)
    if job is None:
        raise ValueError(f"IndexingJob {job_id} not found.")

    # Idempotency guard: never re-run a terminal job
    if JobState(job.state) in TERMINAL_JOB_STATES:
        return job

    repo = db.get(Repository, job.repository_id)
    if repo is None:
        job.state = JobState.FAILED.value
        job.error_code = "REPOSITORY_DELETED"
        job.error_message = "Repository was deleted before ingestion started."
        job.completed_at = _utcnow()
        db.commit()
        return job

    repo_dir = _safe_repo_dir(repo.id, cfg)
    repo_dir.mkdir(parents=True, exist_ok=True)
    temp_work_dir = Path(tempfile.mkdtemp(prefix=f"repomind-job-{job.id.hex[:8]}-"))
    staging_sanitized = repo_dir / f".staging-sanitized-{job.id.hex[:8]}"

    try:
        _check_cancel(db, job)
        job.started_at = job.started_at or _utcnow()
        job.error_code = None
        job.error_message = None
        repo.status = RepositoryStatus.INGESTING.value
        db.commit()

        # 1. Fetch (GitHub) or Extract (ZIP)
        if repo.source_type == RepositorySourceType.GITHUB.value:
            _transition(
                db,
                job,
                state=JobState.FETCHING,
                progress_pct=15,
                message=f"Cloning {repo.name} ({repo.branch})...",
            )
            _check_cancel(db, job)

            github_pat: str | None = None
            if job.triggered_by_user_id:
                trigger_user = db.get(User, job.triggered_by_user_id)
                if trigger_user and trigger_user.github_pat_encrypted:
                    try:
                        github_pat = decrypt_secret(trigger_user.github_pat_encrypted, settings=cfg)
                    except Exception:
                        github_pat = None

            raw_source_dir = temp_work_dir / "cloned"
            try:
                commit_sha = clone_fn(
                    canonical_url=repo.source_url or "",
                    branch=repo.branch,
                    target_dir=raw_source_dir,
                    github_pat=github_pat,
                    timeout_seconds=cfg.git_clone_timeout_seconds,
                )
            except (TimeoutError, ConnectionError) as exc:
                raise TransientIngestionError(str(exc)) from exc

            if commit_sha:
                repo.commit_sha = commit_sha
        else:
            _transition(
                db,
                job,
                state=JobState.EXTRACTING,
                progress_pct=20,
                message="Validating and extracting ZIP archive safely...",
            )
            _check_cancel(db, job)
            archive_path = Path(
                (job.metadata_json or {}).get("archive_path")
                or str(repo_dir / "uploads" / "archive.zip")
            )
            if not archive_path.exists():
                raise ValueError("Uploaded ZIP archive is missing.")

            raw_source_dir = extract_zip_safely(
                zip_path=archive_path,
                extract_dir=temp_work_dir / "extracted",
                settings=cfg,
                cancel_check=lambda: _check_cancel(db, job),
            )

        # 2. Secret Scanning & Redaction (NEVER executes code; NEVER stores plaintext secrets)
        _check_cancel(db, job)
        _transition(
            db,
            job,
            state=JobState.SCANNING,
            progress_pct=45,
            message="Running secret scan and redacting sensitive content...",
        )

        def _on_scan_progress(scanned: int, total: int) -> None:
            pct = 45 + int((scanned / max(1, total)) * 35)
            job.files_discovered = total
            job.files_scanned = scanned
            job.progress_pct = min(80, pct)
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=repo.id,
                state=JobState.SCANNING.value,
                progress_pct=job.progress_pct,
                files_discovered=total,
                files_scanned=scanned,
                message=f"Scanned {scanned}/{total} files...",
            )

        scan_result = scan_and_sanitize_repository(
            source_dir=raw_source_dir,
            sanitized_dir=staging_sanitized,
            max_single_file_bytes=cfg.max_single_file_bytes,
            max_files=cfg.max_files_per_repo,
            progress_callback=_on_scan_progress,
            cancel_check=lambda: _check_cancel(db, job),
        )

        # 3. Persist Inventory & Secret Findings Atomically
        _check_cancel(db, job)
        _transition(
            db,
            job,
            state=JobState.SCANNING,
            progress_pct=90,
            files_discovered=len(scan_result.files),
            files_scanned=len(scan_result.files),
            message="File inventory and secret scan complete; finalizing workspace...",
        )

        # Atomic directory publish for sanitized source copy
        live_sanitized = repo_dir / "sanitized"
        backup_sanitized = repo_dir / f".old-sanitized-{job.id.hex[:8]}"
        if live_sanitized.exists():
            live_sanitized.rename(backup_sanitized)
        staging_sanitized.rename(live_sanitized)
        if backup_sanitized.exists():
            shutil.rmtree(backup_sanitized, ignore_errors=True)

        # Replace previous file inventory and findings cleanly in one transaction
        db.execute(delete(RepositoryFile).where(RepositoryFile.repository_id == repo.id))
        db.execute(delete(SecretScanFinding).where(SecretScanFinding.repository_id == repo.id))

        for file_item in scan_result.files:
            db.add(
                RepositoryFile(
                    repository_id=repo.id,
                    file_path=file_item.file_path,
                    branch=repo.branch,
                    language=file_item.language,
                    content_hash=file_item.content_hash,
                    line_count=file_item.line_count,
                    byte_size=file_item.byte_size,
                    is_excluded=file_item.is_excluded,
                    exclusion_reason=file_item.exclusion_reason,
                    secrets_redacted_count=file_item.secrets_redacted_count,
                )
            )

        for finding in scan_result.findings:
            db.add(
                SecretScanFinding(
                    repository_id=repo.id,
                    job_id=job.id,
                    file_path=finding.file_path,
                    line_number=finding.line_number,
                    rule_id=finding.rule_id,
                    category=finding.category,
                    severity=finding.severity,
                    scanner=finding.scanner,
                    secret_fingerprint=finding.secret_fingerprint,
                    redacted_preview=finding.redacted_preview,
                    action_taken=finding.action_taken,
                    remediation=finding.remediation,
                )
            )

        now = _utcnow()
        indexable_files = sum(1 for f in scan_result.files if not f.is_excluded)
        repo.file_count = indexable_files
        repo.total_size_bytes = scan_result.total_size_bytes
        repo.language_stats = scan_result.language_stats
        repo.secrets_findings_count = len(scan_result.findings)
        repo.secrets_redacted_count = scan_result.secrets_redacted_count
        repo.status = RepositoryStatus.READY_FOR_PARSING.value
        repo.last_ingested_at = now

        job.state = JobState.COMPLETED.value
        job.progress_pct = 100
        job.completed_at = now
        job.metadata_json = {
            **(job.metadata_json or {}),
            "gitleaks_used": scan_result.gitleaks_used,
            "findings_count": len(scan_result.findings),
            "milestone_reached": RepositoryStatus.READY_FOR_PARSING.value,
        }
        db.commit()

        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.COMPLETED.value,
            progress_pct=100,
            files_discovered=job.files_discovered,
            files_scanned=job.files_scanned,
            message="Repository ingested, scanned, and ready for Stage 3 AST parsing.",
        )

        # Clean up raw uploaded ZIP archive after successful sanitization
        uploads_dir = repo_dir / "uploads"
        if uploads_dir.exists():
            shutil.rmtree(uploads_dir, ignore_errors=True)

        clear_job_cancel(job.id)
        db.refresh(job)
        return job

    except JobCancelledError:
        now = _utcnow()
        job.state = JobState.CANCELLED.value
        job.cancelled_at = job.cancelled_at or now
        job.completed_at = now
        if repo.last_ingested_at is None:
            repo.status = RepositoryStatus.CANCELLED.value
        else:
            repo.status = RepositoryStatus.READY_FOR_PARSING.value
        db.commit()
        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.CANCELLED.value,
            progress_pct=job.progress_pct,
            message="Ingestion job cancelled safely.",
        )
        clear_job_cancel(job.id)
        db.refresh(job)
        return job

    except TransientIngestionError:
        # Propagate so Celery task wrapper can increment retry_count and retry with backoff
        raise

    except Exception as exc:
        now = _utcnow()
        safe_message = _sanitize_public_error(exc)
        job.state = JobState.FAILED.value
        job.error_code = exc.__class__.__name__.upper()[:60]
        job.error_message = safe_message
        job.completed_at = now
        repo.status = RepositoryStatus.FAILED.value
        db.commit()
        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.FAILED.value,
            progress_pct=job.progress_pct,
            message="Ingestion failed.",
            error_message=safe_message,
        )
        db.refresh(job)
        return job

    finally:
        # Always clean up temporary extraction/clone and uncommitted staging directories
        shutil.rmtree(temp_work_dir, ignore_errors=True)
        if staging_sanitized.exists():
            shutil.rmtree(staging_sanitized, ignore_errors=True)
