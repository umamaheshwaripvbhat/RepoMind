"""Stage 4 API endpoints: embedding & BM25S indexing, version status, and hybrid search."""

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import get_db
from app.schemas.indexing import (
    IndexBuildRequest,
    IndexingStatusResponse,
    RetrievalRequest,
    RetrievalResponse,
)
from app.schemas.repository import IndexingJobResponse
from app.services.indexing_service import (
    get_indexing_status,
    search_repository,
    start_repository_indexing,
)

router = APIRouter(prefix="/repos", tags=["indexing", "search"])


@router.post(
    "/{repo_id}/index",
    response_model=IndexingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Generate embeddings (pgvector) and build versioned bm25s lexical index",
)
def post_index_repo(
    repo_id: UUID,
    payload: IndexBuildRequest | None = None,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingJobResponse:
    req = payload or IndexBuildRequest()
    return start_repository_indexing(
        db,
        repo_id=repo_id,
        user=auth.user,
        batch_size=req.batch_size,
        force_rebuild=req.force_rebuild,
    )


@router.get(
    "/{repo_id}/indexing-status",
    response_model=IndexingStatusResponse,
    summary="Inspect repository embedding, vector, BM25S, and reranker version metadata",
)
def get_repo_indexing_status(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingStatusResponse:
    return get_indexing_status(db, repo_id=repo_id, user_id=auth.user.id)


@router.post(
    "/{repo_id}/search",
    response_model=RetrievalResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Execute vector, BM25S, hybrid (RRF), or Cross-Encoder reranked code search",
)
def post_search_repo(
    repo_id: UUID,
    payload: RetrievalRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> RetrievalResponse:
    return search_repository(
        db,
        repo_id=repo_id,
        user_id=auth.user.id,
        request=payload,
    )
