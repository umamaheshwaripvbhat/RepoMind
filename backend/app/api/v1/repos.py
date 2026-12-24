"""Stage 2 Repository Management, GitHub/ZIP ingestion, inventory & secret-finding endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context, get_rate_limiter
from app.core.database import get_db
from app.core.rate_limit import RateLimiter
from app.schemas.auth import MessageResponse
from app.schemas.repository import (
    FindingReviewRequest,
    GitHubRepoCreateRequest,
    IndexingJobResponse,
    RepositoryCreateResponse,
    RepositoryDetailResponse,
    RepositoryFileItem,
    RepositorySummary,
    RepositoryUpdateRequest,
    SecretFindingItem,
)
from app.services.repository_service import (
    connect_github_repository,
    delete_repository,
    get_repository_detail,
    get_repository_for_user,
    list_repository_files,
    list_secret_findings,
    list_workspace_repositories,
    rename_repository,
    review_secret_finding,
    to_job_response,
    upload_zip_repository,
)

router = APIRouter(prefix="/repos", tags=["repositories"])


@router.get(
    "",
    response_model=list[RepositorySummary],
    summary="List repositories in a workspace",
)
def get_repos(
    workspace_id: UUID = Query(...),
    repo_status: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[RepositorySummary]:
    return list_workspace_repositories(
        db,
        workspace_id=workspace_id,
        user_id=auth.user.id,
        status_filter=repo_status,
        query=q,
    )


@router.post(
    "/github",
    response_model=RepositoryCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Connect a GitHub HTTPS repository and start background ingestion",
)
def post_github_repo(
    payload: GitHubRepoCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
) -> RepositoryCreateResponse:
    rate_limiter.check(
        bucket="repo_ingest",
        identifier=str(auth.user.id),
        limit=20,
        window_seconds=3600,
    )
    return connect_github_repository(
        db,
        user=auth.user,
        workspace_id=payload.workspace_id,
        url=payload.url,
        branch=payload.branch,
        name=payload.name,
    )


@router.post(
    "/upload",
    response_model=RepositoryCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Upload a ZIP repository archive and start background ingestion",
)
def post_zip_repo(
    workspace_id: UUID = Form(...),
    name: str | None = Form(default=None),
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
) -> RepositoryCreateResponse:
    rate_limiter.check(
        bucket="repo_ingest",
        identifier=str(auth.user.id),
        limit=20,
        window_seconds=3600,
    )
    return upload_zip_repository(
        db,
        user=auth.user,
        workspace_id=workspace_id,
        upload_file=file,
        name=name,
    )


@router.get(
    "/{repo_id}",
    response_model=RepositoryDetailResponse,
    summary="Get repository metadata, job history, and secret scan summary",
)
def get_repo_detail(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> RepositoryDetailResponse:
    return get_repository_detail(db, repo_id=repo_id, user_id=auth.user.id)


@router.patch(
    "/{repo_id}",
    response_model=RepositorySummary,
    dependencies=[Depends(enforce_csrf)],
    summary="Rename repository (requires ADMIN or OWNER)",
)
def patch_repo(
    repo_id: UUID,
    payload: RepositoryUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> RepositorySummary:
    return rename_repository(
        db,
        repo_id=repo_id,
        user_id=auth.user.id,
        new_name=payload.name,
    )


@router.delete(
    "/{repo_id}",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Delete repository and clean up stored workspace files (OWNER only)",
)
def delete_repo(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    delete_repository(db, repo_id=repo_id, user_id=auth.user.id)
    return MessageResponse(status="ok", message="Repository and associated files deleted.")


@router.get(
    "/{repo_id}/files",
    response_model=list[RepositoryFileItem],
    summary="List repository file inventory",
)
def get_repo_files(
    repo_id: UUID,
    language: str | None = Query(default=None),
    prefix: str | None = Query(default=None),
    include_excluded: bool = Query(default=True),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[RepositoryFileItem]:
    return list_repository_files(
        db,
        repo_id=repo_id,
        user_id=auth.user.id,
        language=language,
        prefix=prefix,
        include_excluded=include_excluded,
    )


@router.get(
    "/{repo_id}/findings",
    response_model=list[SecretFindingItem],
    summary="List safe secret-scan findings with remediation guidance (never exposes secrets)",
)
def get_repo_findings(
    repo_id: UUID,
    include_false_positives: bool = Query(default=True),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[SecretFindingItem]:
    return list_secret_findings(
        db,
        repo_id=repo_id,
        user_id=auth.user.id,
        include_false_positives=include_false_positives,
    )


@router.patch(
    "/{repo_id}/findings/{finding_id}",
    response_model=SecretFindingItem,
    dependencies=[Depends(enforce_csrf)],
    summary="Mark or unmark a secret scan finding as a false positive (ADMIN or OWNER)",
)
def patch_repo_finding(
    repo_id: UUID,
    finding_id: UUID,
    payload: FindingReviewRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> SecretFindingItem:
    return review_secret_finding(
        db,
        repo_id=repo_id,
        finding_id=finding_id,
        actor=auth.user,
        is_false_positive=payload.is_false_positive,
        false_positive_reason=payload.false_positive_reason,
    )


@router.get(
    "/{repo_id}/jobs",
    response_model=list[IndexingJobResponse],
    summary="List ingestion jobs for a repository",
)
def get_repo_jobs(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[IndexingJobResponse]:
    repo = get_repository_for_user(db, repo_id=repo_id, user_id=auth.user.id)
    return [to_job_response(job) for job in repo.jobs[:20]]
