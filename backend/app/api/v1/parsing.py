"""Stage 3 API endpoints for Tree-sitter parsing, file content, symbols, chunks, and imports."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, enforce_csrf, get_auth_context
from app.core.database import get_db
from app.models.parsing import SymbolType
from app.schemas.parsing import (
    CodeChunkItem,
    CodeSymbolDetailResponse,
    CodeSymbolItem,
    FileContentResponse,
    FileImportItem,
    ParsingStatusResponse,
)
from app.schemas.repository import IndexingJobResponse
from app.services.parsing_service import (
    get_file_content,
    get_parsing_status,
    get_symbol_detail,
    list_file_chunks,
    list_file_imports,
    list_file_symbols,
    search_repository_symbols,
    start_repository_parsing,
)

router = APIRouter(prefix="/repos", tags=["parsing"])


@router.post(
    "/{repo_id}/parse",
    response_model=IndexingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_csrf)],
    summary="Start Tree-sitter AST parsing and AST-aware code chunking",
)
def post_parse_repo(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> IndexingJobResponse:
    return start_repository_parsing(db, repo_id=repo_id, user=auth.user)


@router.get(
    "/{repo_id}/parsing-status",
    response_model=ParsingStatusResponse,
    summary="Get repository AST parsing status, version metadata, and parsing errors",
)
def get_repo_parsing_status(
    repo_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> ParsingStatusResponse:
    return get_parsing_status(db, repo_id=repo_id, user_id=auth.user.id)


@router.get(
    "/{repo_id}/files/{file_id}/content",
    response_model=FileContentResponse,
    summary="Retrieve secret-redacted source content for a repository file",
)
def get_repo_file_content(
    repo_id: UUID,
    file_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> FileContentResponse:
    return get_file_content(db, repo_id=repo_id, file_id=file_id, user_id=auth.user.id)


@router.get(
    "/{repo_id}/files/{file_id}/symbols",
    response_model=list[CodeSymbolItem],
    summary="List extracted AST symbols for a file",
)
def get_repo_file_symbols(
    repo_id: UUID,
    file_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[CodeSymbolItem]:
    return list_file_symbols(db, repo_id=repo_id, file_id=file_id, user_id=auth.user.id)


@router.get(
    "/{repo_id}/files/{file_id}/chunks",
    response_model=list[CodeChunkItem],
    summary="List AST-aware or fallback code chunks generated for a file",
)
def get_repo_file_chunks(
    repo_id: UUID,
    file_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[CodeChunkItem]:
    return list_file_chunks(db, repo_id=repo_id, file_id=file_id, user_id=auth.user.id)


@router.get(
    "/{repo_id}/files/{file_id}/imports",
    response_model=list[FileImportItem],
    summary="List static import and re-export statements extracted from a file",
)
def get_repo_file_imports(
    repo_id: UUID,
    file_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[FileImportItem]:
    return list_file_imports(db, repo_id=repo_id, file_id=file_id, user_id=auth.user.id)


@router.get(
    "/{repo_id}/symbols",
    response_model=list[CodeSymbolItem],
    summary="Search extracted symbols across the repository",
)
def get_repo_symbols(
    repo_id: UUID,
    q: str | None = Query(default=None, max_length=120),
    symbol_type: SymbolType | None = Query(default=None),
    language: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[CodeSymbolItem]:
    return search_repository_symbols(
        db,
        repo_id=repo_id,
        user_id=auth.user.id,
        query=q,
        symbol_type=symbol_type.value if symbol_type else None,
        language=language,
        limit=limit,
    )


@router.get(
    "/{repo_id}/symbols/{symbol_id}",
    response_model=CodeSymbolDetailResponse,
    summary="Get full details, relationships, and chunks for a single symbol",
)
def get_repo_symbol_detail(
    repo_id: UUID,
    symbol_id: UUID,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> CodeSymbolDetailResponse:
    return get_symbol_detail(
        db, repo_id=repo_id, symbol_id=symbol_id, user_id=auth.user.id
    )
