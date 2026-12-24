"""Stage 3 Tree-sitter parsing, AST-aware chunking, and File/Symbol Explorer service."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.models.parsing import (
    CodeChunk,
    CodeSymbol,
    FileImport,
    ParsingJobMetadata,
    SymbolRelationship,
    SymbolType,
)
from app.models.repository import (
    TERMINAL_JOB_STATES,
    IndexingJob,
    JobState,
    ParserType,
    ParseStatus,
    Repository,
    RepositoryFile,
    RepositoryStatus,
)
from app.models.user import User
from app.models.workspace import WorkspaceRole
from app.rag.chunker import generate_code_chunks
from app.rag.parser import parse_source_file
from app.schemas.parsing import (
    CodeChunkItem,
    CodeSymbolDetailResponse,
    CodeSymbolItem,
    FileContentResponse,
    FileImportItem,
    ParsingErrorItem,
    ParsingJobMetadataResponse,
    ParsingStatusResponse,
    SymbolRelationshipItem,
)
from app.schemas.repository import IndexingJobResponse
from app.services.job_events import (
    clear_job_cancel,
    is_job_cancelled_in_redis,
    publish_job_event,
)
from app.services.repository_service import (
    JobCancelledError,
    TransientIngestionError,
    _has_active_job,
    _safe_repo_dir,
    _sanitize_public_error,
    get_repository_for_user,
    to_job_response,
)

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _citation_location(file_path: str, start_line: int, end_line: int) -> str:
    return f"{file_path}:L{start_line}-L{end_line}"


def to_symbol_item(sym: CodeSymbol) -> CodeSymbolItem:
    return CodeSymbolItem(
        id=sym.id,
        repository_id=sym.repository_id,
        file_id=sym.file_id,
        name=sym.symbol_name,
        qualified_name=sym.qualified_name,
        symbol_type=SymbolType(sym.symbol_type),
        language=sym.language,
        parent_symbol_id=sym.parent_symbol_id,
        start_line=sym.start_line,
        end_line=sym.end_line,
        start_column=sym.start_column,
        end_column=sym.end_column,
        signature=sym.signature or None,
        content_hash=sym.content_hash,
        index_version=sym.index_version,
        file_path=sym.file_path,
        parameters=list(sym.parameters or []),
        docstring=sym.docstring,
        is_exported=sym.is_exported,
        citation_location=_citation_location(sym.file_path, sym.start_line, sym.end_line),
        created_at=sym.created_at,
    )


def to_chunk_item(chunk: CodeChunk) -> CodeChunkItem:
    raw_ids = list(chunk.symbol_ids or [])
    if not raw_ids and chunk.symbol_id is not None:
        raw_ids = [str(chunk.symbol_id)]
    parsed_ids = [UUID(str(sid)) for sid in raw_ids]
    return CodeChunkItem(
        id=chunk.id,
        repository_id=chunk.repository_id,
        file_id=chunk.file_id,
        symbol_ids=parsed_ids,
        chunk_type=chunk.chunk_type,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        content=chunk.content,
        content_hash=chunk.content_hash,
        token_count=chunk.token_count,
        index_version=chunk.index_version,
        file_path=chunk.file_path,
        branch=chunk.branch,
        language=chunk.language,
        chunk_index=chunk.chunk_index,
        symbol_name=chunk.symbol_name,
        parent_symbol=chunk.parent_symbol,
        embedding_text=chunk.embedding_text,
        contains_redacted_secrets=chunk.contains_redacted_secrets,
        citation_location=_citation_location(chunk.file_path, chunk.start_line, chunk.end_line),
        metadata=dict(chunk.metadata_json or {}),
        created_at=chunk.created_at,
    )


def to_import_item(imp: FileImport) -> FileImportItem:
    return FileImportItem(
        id=imp.id,
        file_id=imp.file_id,
        source_module=imp.source_module,
        imported_names=list(imp.imported_names or []),
        alias=imp.alias,
        import_kind=imp.import_kind,
        is_relative=imp.is_relative,
        line_number=imp.line_number,
        raw_statement=imp.raw_statement,
    )


def to_parsing_meta_response(meta: ParsingJobMetadata) -> ParsingJobMetadataResponse:
    errors = [ParsingErrorItem(**err) for err in (meta.parsing_errors or [])]
    return ParsingJobMetadataResponse(
        id=meta.id,
        job_id=meta.job_id,
        repository_id=meta.repository_id,
        index_version=meta.index_version,
        parser_engine=meta.parser_engine,
        files_total=meta.files_total,
        files_parsed_ast=meta.files_parsed_ast,
        files_fallback_chunked=meta.files_fallback_chunked,
        files_with_errors=meta.files_with_errors,
        files_skipped=meta.files_skipped,
        symbols_extracted=meta.symbols_extracted,
        chunks_created=meta.chunks_created,
        imports_extracted=meta.imports_extracted,
        relationships_extracted=meta.relationships_extracted,
        parsing_errors=errors,
        created_at=meta.created_at,
        updated_at=meta.updated_at,
    )


def _dispatch_parse_task(job_id: UUID) -> str | None:
    from app.workers.tasks import parse_repository_task

    try:
        async_result = parse_repository_task.apply_async(args=[str(job_id)], queue="indexing")
        return str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery parse task: %s", exc.__class__.__name__)
        return None


def start_repository_parsing(
    db: Session,
    *,
    repo_id: UUID,
    user: User,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> IndexingJobResponse:
    """Create and enqueue a Stage 3 AST parsing & chunking job (requires MEMBER+)."""
    cfg = settings or get_settings()
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )

    active = _has_active_job(db, repo.id)
    if active is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="JOB_ALREADY_IN_PROGRESS",
            message="An ingestion or parsing job is already active for this repository.",
            details={"active_job_id": str(active.id)},
        )

    sanitized_dir = _safe_repo_dir(repo.id, cfg) / "sanitized"
    if repo.last_ingested_at is None or not sanitized_dir.exists():
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="REPOSITORY_NOT_INGESTED",
            message="Complete repository ingestion before starting source-code parsing.",
        )

    index_version = f"v{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
    job = IndexingJob(
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        triggered_by_user_id=user.id,
        idempotency_key=f"parse:{repo.id}:{index_version}",
        state=JobState.QUEUED.value,
        progress_pct=0,
        metadata_json={"job_type": "parse", "index_version": index_version},
    )
    db.add(job)
    db.flush()

    meta = ParsingJobMetadata(
        job_id=job.id,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        index_version=index_version,
        parser_engine="tree-sitter",
    )
    db.add(meta)
    repo.status = RepositoryStatus.PARSING.value
    db.commit()
    db.refresh(job)

    publish_job_event(
        job_id=job.id,
        repository_id=repo.id,
        state=JobState.QUEUED.value,
        progress_pct=0,
        message="AST parsing and chunking job queued.",
    )

    dispatcher = dispatch_task or _dispatch_parse_task
    task_id = dispatcher(job.id)
    if task_id:
        job.celery_task_id = task_id
        db.commit()
        db.refresh(job)

    return to_job_response(job)


def _check_cancel(db: Session, job: IndexingJob) -> None:
    if is_job_cancelled_in_redis(job.id):
        raise JobCancelledError("Cancelled via Redis cooperative flag.")
    db.refresh(job)
    if job.cancelled_at is not None or job.state == JobState.CANCELLED.value:
        raise JobCancelledError("Cancelled via database state.")


def execute_parsing_job(
    db: Session,
    *,
    job_id: UUID,
    settings: Settings | None = None,
) -> IndexingJob:
    """Parse sanitized files with Tree-sitter, generate AST chunks, and publish index version.

    Job States (per-stage job model):
      QUEUED -> PARSING -> CHUNKING -> COMPLETED (or FAILED / CANCELLED)
    Repository Milestone:
      Advances `repository.status` to `ready_for_embedding` (NOT ready for RAG yet).

    Idempotent & version-safe:
    - Re-running on a terminal job is a safe no-op.
    - New symbols, chunks, imports, and relationships are written under a fresh
      `index_version`, and prior versions are pruned only when the new version commits.
    - Never marks the repository as ready for RAG; uses `ready_for_embedding`.
    """
    cfg = settings or get_settings()
    job = db.get(IndexingJob, job_id)
    if job is None:
        raise ValueError(f"Parsing job {job_id} not found.")

    if JobState(job.state) in TERMINAL_JOB_STATES:
        return job

    repo = db.get(Repository, job.repository_id)
    if repo is None:
        job.state = JobState.FAILED.value
        job.error_code = "REPOSITORY_DELETED"
        job.error_message = "Repository was deleted before parsing started."
        job.completed_at = _utcnow()
        db.commit()
        return job

    index_version = str(
        (job.metadata_json or {}).get("index_version") or f"v-{job.id.hex[:12]}"
    )
    meta = db.scalar(select(ParsingJobMetadata).where(ParsingJobMetadata.job_id == job.id))
    if meta is None:
        meta = ParsingJobMetadata(
            job_id=job.id,
            workspace_id=repo.workspace_id,
            repository_id=repo.id,
            index_version=index_version,
            parser_engine="tree-sitter",
        )
        db.add(meta)
        db.flush()

    sanitized_root = (_safe_repo_dir(repo.id, cfg) / "sanitized").resolve()

    try:
        _check_cancel(db, job)
        job.started_at = job.started_at or _utcnow()
        job.state = JobState.PARSING.value
        job.progress_pct = 10
        job.error_code = None
        job.error_message = None
        repo.status = RepositoryStatus.PARSING.value
        db.commit()

        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.PARSING.value,
            progress_pct=10,
            message="Starting Tree-sitter AST parsing...",
        )

        if not sanitized_root.exists():
            raise TransientIngestionError(
                "Sanitized repository workspace directory is unavailable."
            )

        repo_files = list(
            db.scalars(
                select(RepositoryFile)
                .where(RepositoryFile.repository_id == repo.id)
                .order_by(RepositoryFile.file_path.asc())
            ).all()
        )
        total_files = len(repo_files)
        job.files_discovered = total_files
        meta.files_total = total_files

        # Clean up any partial rows from an earlier interrupted attempt of THIS index_version
        db.execute(
            delete(SymbolRelationship).where(
                SymbolRelationship.repository_id == repo.id,
                SymbolRelationship.index_version == index_version,
            )
        )
        db.execute(
            delete(CodeChunk).where(
                CodeChunk.repository_id == repo.id,
                CodeChunk.index_version == index_version,
            )
        )
        db.execute(
            delete(FileImport).where(
                FileImport.repository_id == repo.id,
                FileImport.index_version == index_version,
            )
        )
        db.execute(
            delete(CodeSymbol).where(
                CodeSymbol.repository_id == repo.id,
                CodeSymbol.index_version == index_version,
            )
        )
        db.flush()

        files_parsed_ast = 0
        files_fallback = 0
        files_with_errors = 0
        files_skipped = 0
        total_symbols = 0
        total_chunks = 0
        total_imports = 0
        total_relationships = 0
        parsing_errors: list[dict] = []

        staged_results: list[tuple[RepositoryFile, str, object]] = []

        # Phase 1: Parse every non-excluded file safely
        for idx, file_row in enumerate(repo_files, start=1):
            if idx % 15 == 0:
                _check_cancel(db, job)

            if file_row.is_excluded:
                file_row.parser_type = ParserType.NONE.value
                file_row.parse_status = ParseStatus.SKIPPED.value
                file_row.parse_error = None
                file_row.symbol_count = 0
                file_row.chunk_count = 0
                file_row.index_version = index_version
                files_skipped += 1
                continue

            full_path = (sanitized_root / file_row.file_path).resolve()
            if not full_path.is_relative_to(sanitized_root) or not full_path.is_file():
                file_row.parser_type = ParserType.NONE.value
                file_row.parse_status = ParseStatus.FAILED.value
                file_row.parse_error = "Sanitized source file missing."
                file_row.index_version = index_version
                files_with_errors += 1
                parsing_errors.append(
                    {
                        "file_path": file_row.file_path,
                        "language": file_row.language,
                        "line_number": 1,
                        "column": 1,
                        "message": "Sanitized source file missing from storage.",
                    }
                )
                continue

            try:
                source_text = full_path.read_text(encoding="utf-8", errors="replace")
                parsed = parse_source_file(
                    file_path=file_row.file_path,
                    source_text=source_text,
                    language=file_row.language,
                )
                file_row.parser_type = parsed.parser_type
                file_row.parse_status = parsed.parse_status
                file_row.index_version = index_version

                if parsed.syntax_errors:
                    files_with_errors += 1
                    first_err = parsed.syntax_errors[0]
                    file_row.parse_error = first_err.message
                    for err in parsed.syntax_errors[:5]:
                        if len(parsing_errors) < 100:
                            parsing_errors.append(
                                {
                                    "file_path": file_row.file_path,
                                    "language": parsed.language,
                                    "line_number": err.line_number,
                                    "column": err.column,
                                    "message": err.message,
                                }
                            )
                else:
                    file_row.parse_error = None

                if parsed.parser_type == "tree_sitter":
                    files_parsed_ast += 1
                else:
                    files_fallback += 1

                staged_results.append((file_row, source_text, parsed))
            except Exception as exc:
                # Never halt the whole repository if a single file triggers a parser error
                files_with_errors += 1
                file_row.parser_type = ParserType.FALLBACK.value
                file_row.parse_status = ParseStatus.FAILED.value
                file_row.parse_error = _sanitize_public_error(exc)
                file_row.index_version = index_version
                if len(parsing_errors) < 100:
                    parsing_errors.append(
                        {
                            "file_path": file_row.file_path,
                            "language": file_row.language,
                            "line_number": 1,
                            "column": 1,
                            "message": file_row.parse_error,
                        }
                    )

            if idx % 20 == 0 or idx == total_files:
                pct = 10 + int((idx / max(1, total_files)) * 50)
                job.files_scanned = idx
                job.progress_pct = min(60, pct)
                db.commit()
                publish_job_event(
                    job_id=job.id,
                    repository_id=repo.id,
                    state=JobState.PARSING.value,
                    progress_pct=job.progress_pct,
                    files_discovered=total_files,
                    files_scanned=idx,
                    message=f"Parsed {idx}/{total_files} files...",
                )

        # Phase 2: Persist symbols, imports, relationships, and generate AST-aware chunks
        _check_cancel(db, job)
        job.state = JobState.CHUNKING.value
        job.progress_pct = 65
        db.commit()
        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.CHUNKING.value,
            progress_pct=65,
            files_discovered=total_files,
            files_scanned=total_files,
            message="Generating AST-aware code chunks and symbol relationships...",
        )

        total_staged = len(staged_results)
        for s_idx, (file_row, source_text, parsed) in enumerate(staged_results, start=1):
            if s_idx % 20 == 0:
                _check_cancel(db, job)

            # Insert symbols in two passes so parent_symbol_id links accurately
            local_to_db_id: dict[str, UUID] = {}
            symbol_rows: list[tuple[object, CodeSymbol]] = []
            for sym in parsed.symbols:
                sym_uuid = uuid4()
                local_to_db_id[sym.local_id] = sym_uuid
                row = CodeSymbol(
                    id=sym_uuid,
                    workspace_id=repo.workspace_id,
                    repository_id=repo.id,
                    file_id=file_row.id,
                    index_version=index_version,
                    file_path=file_row.file_path,
                    symbol_name=sym.symbol_name[:255],
                    qualified_name=sym.qualified_name[:512],
                    symbol_type=sym.symbol_type,
                    language=sym.language,
                    parent_symbol_id=None,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    start_column=sym.start_column,
                    end_column=sym.end_column,
                    start_byte=sym.start_byte,
                    end_byte=sym.end_byte,
                    signature=sym.signature or "",
                    parameters=sym.parameters,
                    docstring=sym.docstring,
                    is_exported=sym.is_exported,
                    content_hash=sym.content_hash,
                )
                db.add(row)
                symbol_rows.append((sym, row))

            db.flush()
            for sym, row in symbol_rows:
                if sym.parent_local_id and sym.parent_local_id in local_to_db_id:
                    row.parent_symbol_id = local_to_db_id[sym.parent_local_id]

            # Persist imports
            for imp in parsed.imports:
                db.add(
                    FileImport(
                        workspace_id=repo.workspace_id,
                        repository_id=repo.id,
                        file_id=file_row.id,
                        index_version=index_version,
                        source_module=imp.source_module,
                        imported_names=imp.imported_names,
                        alias=imp.alias,
                        import_kind=imp.import_kind,
                        is_relative=imp.is_relative,
                        line_number=imp.line_number,
                        raw_statement=imp.raw_statement,
                    )
                )

            # Persist relationships
            for rel in parsed.relationships:
                source_uuid = local_to_db_id.get(rel.source_local_id)
                if source_uuid is None:
                    continue
                target_uuid = (
                    local_to_db_id.get(rel.target_local_id) if rel.target_local_id else None
                )
                db.add(
                    SymbolRelationship(
                        workspace_id=repo.workspace_id,
                        repository_id=repo.id,
                        file_id=file_row.id,
                        index_version=index_version,
                        source_symbol_id=source_uuid,
                        target_symbol_id=target_uuid,
                        target_name=rel.target_name[:255],
                        relationship_type=rel.relationship_type,
                        resolution_status=rel.resolution_status,
                        line_number=rel.line_number,
                    )
                )

            # Generate and persist AST-aware or fallback chunks
            chunks = generate_code_chunks(
                parsed=parsed,
                source_text=source_text,
                branch=repo.branch,
            )
            for chunk in chunks:
                linked_symbol_id = (
                    local_to_db_id.get(chunk.symbol_local_id)
                    if chunk.symbol_local_id
                    else None
                )
                # Collect primary symbol plus any symbols fully contained inside this chunk span
                chunk_symbol_ids: list[str] = []
                if linked_symbol_id is not None:
                    chunk_symbol_ids.append(str(linked_symbol_id))
                for sym_obj, sym_row in symbol_rows:
                    if (
                        sym_obj.start_line >= chunk.start_line
                        and sym_obj.end_line <= chunk.end_line
                    ):
                        sid_str = str(sym_row.id)
                        if sid_str not in chunk_symbol_ids:
                            chunk_symbol_ids.append(sid_str)

                db.add(
                    CodeChunk(
                        workspace_id=repo.workspace_id,
                        repository_id=repo.id,
                        file_id=file_row.id,
                        symbol_id=linked_symbol_id,
                        symbol_ids=chunk_symbol_ids,
                        index_version=index_version,
                        file_path=file_row.file_path,
                        branch=repo.branch,
                        language=parsed.language,
                        chunk_type=chunk.chunk_type,
                        chunk_index=chunk.chunk_index,
                        symbol_name=chunk.symbol_name[:255] if chunk.symbol_name else None,
                        parent_symbol=(
                            chunk.parent_symbol[:255] if chunk.parent_symbol else None
                        ),
                        start_line=chunk.start_line,
                        end_line=chunk.end_line,
                        content=chunk.content,
                        embedding_text=chunk.embedding_text,
                        content_hash=chunk.content_hash,
                        token_count=chunk.token_count,
                        contains_redacted_secrets=chunk.contains_redacted_secrets,
                        metadata_json=chunk.metadata,
                    )
                )

            file_row.symbol_count = len(parsed.symbols)
            file_row.chunk_count = len(chunks)
            total_symbols += len(parsed.symbols)
            total_chunks += len(chunks)
            total_imports += len(parsed.imports)
            total_relationships += len(parsed.relationships)

            if s_idx % 20 == 0 or s_idx == total_staged:
                pct = 65 + int((s_idx / max(1, total_staged)) * 25)
                job.progress_pct = min(90, pct)
                publish_job_event(
                    job_id=job.id,
                    repository_id=repo.id,
                    state=JobState.CHUNKING.value,
                    progress_pct=job.progress_pct,
                    files_discovered=total_files,
                    files_scanned=total_files,
                    message=f"Chunked {s_idx}/{total_staged} files ({total_chunks} chunks)...",
                )

        # Phase 3: Atomic version switch — prune retired older versions only after success
        _check_cancel(db, job)
        db.execute(
            delete(SymbolRelationship).where(
                SymbolRelationship.repository_id == repo.id,
                SymbolRelationship.index_version != index_version,
            )
        )
        db.execute(
            delete(CodeChunk).where(
                CodeChunk.repository_id == repo.id,
                CodeChunk.index_version != index_version,
            )
        )
        db.execute(
            delete(FileImport).where(
                FileImport.repository_id == repo.id,
                FileImport.index_version != index_version,
            )
        )
        db.execute(
            delete(CodeSymbol).where(
                CodeSymbol.repository_id == repo.id,
                CodeSymbol.index_version != index_version,
            )
        )

        now = _utcnow()
        meta.files_parsed_ast = files_parsed_ast
        meta.files_fallback_chunked = files_fallback
        meta.files_with_errors = files_with_errors
        meta.files_skipped = files_skipped
        meta.symbols_extracted = total_symbols
        meta.chunks_created = total_chunks
        meta.imports_extracted = total_imports
        meta.relationships_extracted = total_relationships
        meta.parsing_errors = parsing_errors

        repo.current_index_version = index_version
        repo.symbol_count = total_symbols
        repo.chunk_count = total_chunks
        repo.parsing_error_count = files_with_errors
        repo.last_parsed_at = now
        # Explicitly mark ready_for_embedding (NOT ready for RAG yet!)
        repo.status = RepositoryStatus.READY_FOR_EMBEDDING.value

        job.state = JobState.COMPLETED.value
        job.progress_pct = 100
        job.completed_at = now
        job.metadata_json = {
            **(job.metadata_json or {}),
            "milestone_reached": RepositoryStatus.READY_FOR_EMBEDDING.value,
        }
        db.commit()

        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.COMPLETED.value,
            progress_pct=100,
            files_discovered=total_files,
            files_scanned=total_files,
            message=(
                f"Parsing complete: {total_symbols} symbols and {total_chunks} chunks ready "
                "for Stage 4 embeddings."
            ),
        )
        clear_job_cancel(job.id)
        db.refresh(job)
        return job

    except JobCancelledError:
        db.rollback()
        job = db.get(IndexingJob, job_id)
        repo = db.get(Repository, job.repository_id) if job else None
        if job:
            now = _utcnow()
            job.state = JobState.CANCELLED.value
            job.cancelled_at = job.cancelled_at or now
            job.completed_at = now
            if repo:
                repo.status = (
                    RepositoryStatus.READY_FOR_EMBEDDING.value
                    if repo.current_index_version
                    else RepositoryStatus.READY_FOR_PARSING.value
                )
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.CANCELLED.value,
                progress_pct=job.progress_pct,
                message="Parsing job cancelled safely.",
            )
            clear_job_cancel(job.id)
            db.refresh(job)
            return job
        raise

    except TransientIngestionError:
        db.rollback()
        raise

    except Exception as exc:
        db.rollback()
        job = db.get(IndexingJob, job_id)
        if job:
            now = _utcnow()
            safe_msg = _sanitize_public_error(exc)
            job.state = JobState.FAILED.value
            job.error_code = exc.__class__.__name__.upper()[:60]
            job.error_message = safe_msg
            job.completed_at = now
            repo = db.get(Repository, job.repository_id)
            if repo and not repo.current_index_version:
                repo.status = RepositoryStatus.FAILED.value
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.FAILED.value,
                progress_pct=job.progress_pct,
                message="Parsing failed.",
                error_message=safe_msg,
            )
            db.refresh(job)
            return job
        raise


def get_parsing_status(
    db: Session, *, repo_id: UUID, user_id: UUID
) -> ParsingStatusResponse:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    meta = db.scalar(
        select(ParsingJobMetadata)
        .where(ParsingJobMetadata.repository_id == repo.id)
        .order_by(ParsingJobMetadata.created_at.desc())
        .limit(1)
    )
    latest_parse_job = db.get(IndexingJob, meta.job_id) if meta else None

    return ParsingStatusResponse(
        repository_id=repo.id,
        repository_status=RepositoryStatus(repo.status),
        current_index_version=repo.current_index_version,
        symbol_count=repo.symbol_count,
        chunk_count=repo.chunk_count,
        parsing_error_count=repo.parsing_error_count,
        last_parsed_at=repo.last_parsed_at,
        latest_parsing_job=to_job_response(latest_parse_job) if latest_parse_job else None,
        metadata=to_parsing_meta_response(meta) if meta else None,
    )


def _get_repo_file_or_404(
    db: Session, *, repo_id: UUID, file_id: UUID, user_id: UUID
) -> tuple[Repository, RepositoryFile]:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    file_row = db.scalar(
        select(RepositoryFile).where(
            RepositoryFile.id == file_id,
            RepositoryFile.repository_id == repo.id,
        )
    )
    if file_row is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="FILE_NOT_FOUND",
            message="Repository file not found.",
        )
    return repo, file_row


def get_file_content(
    db: Session,
    *,
    repo_id: UUID,
    file_id: UUID,
    user_id: UUID,
    settings: Settings | None = None,
) -> FileContentResponse:
    """Return sanitized file content safely; strictly refuses excluded secret files."""
    cfg = settings or get_settings()
    repo, file_row = _get_repo_file_or_404(
        db, repo_id=repo_id, file_id=file_id, user_id=user_id
    )
    if file_row.is_excluded:
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FILE_EXCLUDED_FOR_SECURITY",
            message=(
                "This file was excluded during security scanning and cannot be viewed "
                f"(reason: {file_row.exclusion_reason or 'excluded'})."
            ),
        )

    sanitized_root = (_safe_repo_dir(repo.id, cfg) / "sanitized").resolve()
    full_path = (sanitized_root / file_row.file_path).resolve()
    if not full_path.is_relative_to(sanitized_root) or not full_path.is_file():
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="FILE_CONTENT_UNAVAILABLE",
            message="Sanitized file content is not available on disk.",
        )

    content = full_path.read_text(encoding="utf-8", errors="replace")
    return FileContentResponse(
        file_id=file_row.id,
        repository_id=repo.id,
        file_path=file_row.file_path,
        branch=file_row.branch,
        language=file_row.language,
        parser_type=ParserType(file_row.parser_type),
        parse_status=ParseStatus(file_row.parse_status),
        parse_error=file_row.parse_error,
        line_count=file_row.line_count,
        byte_size=file_row.byte_size,
        content_hash=file_row.content_hash,
        secrets_redacted_count=file_row.secrets_redacted_count,
        content=content,
    )


def list_file_symbols(
    db: Session, *, repo_id: UUID, file_id: UUID, user_id: UUID
) -> list[CodeSymbolItem]:
    repo, file_row = _get_repo_file_or_404(
        db, repo_id=repo_id, file_id=file_id, user_id=user_id
    )
    stmt = select(CodeSymbol).where(
        CodeSymbol.repository_id == repo.id,
        CodeSymbol.file_id == file_row.id,
    )
    if repo.current_index_version:
        stmt = stmt.where(CodeSymbol.index_version == repo.current_index_version)
    stmt = stmt.order_by(CodeSymbol.start_line.asc(), CodeSymbol.start_column.asc())
    return [to_symbol_item(sym) for sym in db.scalars(stmt).all()]


def list_file_chunks(
    db: Session, *, repo_id: UUID, file_id: UUID, user_id: UUID
) -> list[CodeChunkItem]:
    repo, file_row = _get_repo_file_or_404(
        db, repo_id=repo_id, file_id=file_id, user_id=user_id
    )
    stmt = select(CodeChunk).where(
        CodeChunk.repository_id == repo.id,
        CodeChunk.file_id == file_row.id,
    )
    if repo.current_index_version:
        stmt = stmt.where(CodeChunk.index_version == repo.current_index_version)
    stmt = stmt.order_by(CodeChunk.chunk_index.asc())
    return [to_chunk_item(chunk) for chunk in db.scalars(stmt).all()]


def list_file_imports(
    db: Session, *, repo_id: UUID, file_id: UUID, user_id: UUID
) -> list[FileImportItem]:
    repo, file_row = _get_repo_file_or_404(
        db, repo_id=repo_id, file_id=file_id, user_id=user_id
    )
    stmt = select(FileImport).where(
        FileImport.repository_id == repo.id,
        FileImport.file_id == file_row.id,
    )
    if repo.current_index_version:
        stmt = stmt.where(FileImport.index_version == repo.current_index_version)
    stmt = stmt.order_by(FileImport.line_number.asc())
    return [to_import_item(imp) for imp in db.scalars(stmt).all()]


def search_repository_symbols(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    query: str | None = None,
    symbol_type: str | None = None,
    language: str | None = None,
    limit: int = 200,
) -> list[CodeSymbolItem]:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    stmt = select(CodeSymbol).where(CodeSymbol.repository_id == repo.id)
    if repo.current_index_version:
        stmt = stmt.where(CodeSymbol.index_version == repo.current_index_version)
    if query:
        pattern = f"%{query.strip()}%"
        stmt = stmt.where(CodeSymbol.qualified_name.ilike(pattern))
    if symbol_type:
        stmt = stmt.where(CodeSymbol.symbol_type == symbol_type)
    if language:
        stmt = stmt.where(CodeSymbol.language == language)
    stmt = stmt.order_by(CodeSymbol.file_path.asc(), CodeSymbol.start_line.asc()).limit(limit)
    return [to_symbol_item(sym) for sym in db.scalars(stmt).all()]


def get_symbol_detail(
    db: Session, *, repo_id: UUID, symbol_id: UUID, user_id: UUID
) -> CodeSymbolDetailResponse:
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    sym = db.scalar(
        select(CodeSymbol).where(
            CodeSymbol.id == symbol_id,
            CodeSymbol.repository_id == repo.id,
        )
    )
    if sym is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="SYMBOL_NOT_FOUND",
            message="Code symbol not found.",
        )

    parent = db.get(CodeSymbol, sym.parent_symbol_id) if sym.parent_symbol_id else None
    children = list(
        db.scalars(
            select(CodeSymbol)
            .where(CodeSymbol.parent_symbol_id == sym.id)
            .order_by(CodeSymbol.start_line.asc())
        ).all()
    )
    rels = list(
        db.scalars(
            select(SymbolRelationship)
            .where(SymbolRelationship.source_symbol_id == sym.id)
            .order_by(SymbolRelationship.line_number.asc())
        ).all()
    )
    file_chunks = list(
        db.scalars(
            select(CodeChunk)
            .where(
                CodeChunk.file_id == sym.file_id,
                CodeChunk.index_version == sym.index_version,
            )
            .order_by(CodeChunk.chunk_index.asc())
        ).all()
    )
    sym_id_str = str(sym.id)
    chunks = [
        ch
        for ch in file_chunks
        if ch.symbol_id == sym.id or sym_id_str in (ch.symbol_ids or [])
    ]

    base = to_symbol_item(sym)
    return CodeSymbolDetailResponse(
        **base.model_dump(),
        parent_symbol=to_symbol_item(parent) if parent else None,
        children=[to_symbol_item(c) for c in children],
        relationships=[
            SymbolRelationshipItem(
                id=r.id,
                source_symbol_id=r.source_symbol_id,
                target_symbol_id=r.target_symbol_id,
                target_name=r.target_name,
                relationship_type=r.relationship_type,
                resolution_status=r.resolution_status,
                line_number=r.line_number,
            )
            for r in rels
        ],
        chunks=[to_chunk_item(ch) for ch in chunks],
    )
