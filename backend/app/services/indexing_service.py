"""Stage 4 indexing (BAAI/bge-small-en-v1.5 embeddings + versioned bm25s) and hybrid retrieval."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.models.parsing import CodeChunk, IndexBuildMetadata
from app.models.repository import (
    TERMINAL_JOB_STATES,
    IndexingJob,
    JobState,
    Repository,
    RepositoryStatus,
)
from app.models.user import User
from app.models.workspace import WorkspaceRole
from app.rag.bm25_index import (
    BM25Document,
    TokenizerConfig,
    build_and_publish_bm25_index,
    prune_retired_bm25_versions,
    search_bm25_index,
)
from app.rag.embedder import (
    BaseEmbedder,
    EmbeddingModelError,
    compute_embedding_text_hash,
    get_embedder,
    validate_and_normalize_vector,
)
from app.rag.reranker import (
    BaseReranker,
    RerankerModelError,
    get_reranker,
    rerank_candidates,
)
from app.rag.retriever import (
    FusedCandidate,
    RetrievalFilters,
    deduplicate_ranked_chunks,
    reciprocal_rank_fusion,
    search_dense_vectors,
)
from app.schemas.indexing import (
    IndexBuildMetadataResponse,
    IndexingStatusResponse,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalSource,
    RetrievedCodeChunk,
    SearchTimingsMs,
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


def _active_reranker_config(cfg: Settings) -> dict[str, object]:
    return {
        "model": cfg.reranker_model,
        "version": cfg.reranker_model_version,
        "enabled_default": cfg.reranker_enabled_default,
        "candidate_limit": cfg.rerank_candidate_limit,
    }


def _evaluate_reindex_state(repo: Repository, cfg: Settings) -> tuple[bool, str | None]:
    """Detect whether active embedding model/version/dim or chunk version requires reindexing."""
    if not repo.current_index_version or repo.chunk_count == 0:
        return False, None
    if not repo.vector_index_version or not repo.bm25_index_version:
        return True, "Repository chunks have not been embedded and indexed yet."
    if repo.embedding_model != cfg.embedding_model:
        return (
            True,
            f"Embedding model changed from '{repo.embedding_model}' to '{cfg.embedding_model}'.",
        )
    if repo.embedding_model_version != cfg.embedding_model_version:
        return (
            True,
            f"Embedding model version changed from '{repo.embedding_model_version}' "
            f"to '{cfg.embedding_model_version}'.",
        )
    if repo.embedding_dim != cfg.embedding_dim:
        return (
            True,
            f"Embedding dimension changed from {repo.embedding_dim} to {cfg.embedding_dim}.",
        )
    if repo.embedded_chunk_count < repo.chunk_count:
        return (
            True,
            f"Only {repo.embedded_chunk_count}/{repo.chunk_count} active chunks have embeddings.",
        )
    return False, None


def to_index_build_meta_response(meta: IndexBuildMetadata) -> IndexBuildMetadataResponse:
    return IndexBuildMetadataResponse(
        id=meta.id,
        job_id=meta.job_id,
        repository_id=meta.repository_id,
        commit_sha=meta.commit_sha,
        chunk_index_version=meta.chunk_index_version,
        vector_index_version=meta.vector_index_version,
        bm25_index_version=meta.bm25_index_version,
        embedding_model=meta.embedding_model,
        embedding_model_version=meta.embedding_model_version,
        embedding_dim=meta.embedding_dim,
        batch_size=meta.batch_size,
        chunks_total=meta.chunks_total,
        chunks_embedded=meta.chunks_embedded,
        chunks_reused=meta.chunks_reused,
        bm25_docs_indexed=meta.bm25_docs_indexed,
        bm25_tokenizer_config=dict(meta.bm25_tokenizer_config or {}),
        reranker_config=dict(meta.reranker_config or {}),
        embedding_duration_ms=meta.embedding_duration_ms,
        bm25_duration_ms=meta.bm25_duration_ms,
        created_at=meta.created_at,
        updated_at=meta.updated_at,
    )


def _dispatch_index_task(job_id: UUID) -> str | None:
    from app.workers.tasks import index_repository_task

    try:
        async_result = index_repository_task.apply_async(args=[str(job_id)], queue="indexing")
        return str(async_result.id)
    except Exception as exc:
        logger.warning("Failed to dispatch Celery index task: %s", exc.__class__.__name__)
        return None


def start_repository_indexing(
    db: Session,
    *,
    repo_id: UUID,
    user: User,
    batch_size: int | None = None,
    force_rebuild: bool = False,
    dispatch_task: Callable[[UUID], str | None] | None = None,
    settings: Settings | None = None,
) -> IndexingJobResponse:
    """Enqueue a Stage 4 embedding + versioned BM25S indexing job (requires MEMBER+)."""
    cfg = settings or get_settings()
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user.id, min_role=WorkspaceRole.MEMBER
    )

    active = _has_active_job(db, repo.id)
    if active is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="JOB_ALREADY_IN_PROGRESS",
            message="An indexing or parsing job is already active for this repository.",
            details={"active_job_id": str(active.id)},
        )

    if not repo.current_index_version or repo.chunk_count <= 0:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="REPOSITORY_NOT_PARSED",
            message="Complete Stage 3 AST parsing before generating embeddings and BM25 indexes.",
        )

    effective_batch_size = batch_size or cfg.embedding_batch_size
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    suffix = uuid4().hex[:8]
    vector_version = f"vec-{stamp}-{suffix}"
    bm25_version = f"bm25-{stamp}-{suffix}"
    tok_cfg = TokenizerConfig(version=cfg.bm25_tokenizer_version)

    job = IndexingJob(
        repository_id=repo.id,
        workspace_id=repo.workspace_id,
        triggered_by_user_id=user.id,
        idempotency_key=f"index:{repo.id}:{vector_version}",
        state=JobState.QUEUED.value,
        progress_pct=0,
        metadata_json={
            "job_type": "index",
            "chunk_index_version": repo.current_index_version,
            "vector_index_version": vector_version,
            "bm25_index_version": bm25_version,
            "batch_size": effective_batch_size,
            "force_rebuild": force_rebuild,
        },
    )
    db.add(job)
    db.flush()

    meta = IndexBuildMetadata(
        job_id=job.id,
        workspace_id=repo.workspace_id,
        repository_id=repo.id,
        commit_sha=repo.commit_sha,
        chunk_index_version=repo.current_index_version,
        vector_index_version=vector_version,
        bm25_index_version=bm25_version,
        embedding_model=cfg.embedding_model,
        embedding_model_version=cfg.embedding_model_version,
        embedding_dim=cfg.embedding_dim,
        batch_size=effective_batch_size,
        chunks_total=repo.chunk_count,
        bm25_tokenizer_config=tok_cfg.to_dict(),
        reranker_config=_active_reranker_config(cfg),
    )
    db.add(meta)
    repo.status = RepositoryStatus.INDEXING.value
    db.commit()
    db.refresh(job)

    publish_job_event(
        job_id=job.id,
        repository_id=repo.id,
        state=JobState.QUEUED.value,
        progress_pct=0,
        message="Embedding and BM25S indexing job queued.",
    )

    dispatcher = dispatch_task or _dispatch_index_task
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


def execute_indexing_job(
    db: Session,
    *,
    job_id: UUID,
    embedder: BaseEmbedder | None = None,
    settings: Settings | None = None,
) -> IndexingJob:
    """Generate 384d embeddings, store in pgvector, and atomically publish versioned bm25s index.

    Job States (per-stage job model):
      QUEUED -> EMBEDDING -> BM25_INDEXING -> COMPLETED (or FAILED / CANCELLED)
    Repository Milestone:
      Advances `repository.status` to `ready` once BOTH dense vectors and bm25s are published.
    """
    cfg = settings or get_settings()
    job = db.get(IndexingJob, job_id)
    if job is None:
        raise ValueError(f"Indexing job {job_id} not found.")

    if JobState(job.state) in TERMINAL_JOB_STATES:
        return job

    repo = db.get(Repository, job.repository_id)
    if repo is None:
        job.state = JobState.FAILED.value
        job.error_code = "REPOSITORY_DELETED"
        job.error_message = "Repository was deleted before indexing started."
        job.completed_at = _utcnow()
        db.commit()
        return job

    if not repo.current_index_version:
        job.state = JobState.FAILED.value
        job.error_code = "REPOSITORY_NOT_PARSED"
        job.error_message = "Repository has no parsed chunks ready for embedding."
        job.completed_at = _utcnow()
        repo.status = RepositoryStatus.READY_FOR_PARSING.value
        db.commit()
        return job

    job_meta = dict(job.metadata_json or {})
    chunk_version = str(job_meta.get("chunk_index_version") or repo.current_index_version)
    vector_version = str(
        job_meta.get("vector_index_version") or f"vec-{job.id.hex[:12]}"
    )
    bm25_version = str(job_meta.get("bm25_index_version") or f"bm25-{job.id.hex[:12]}")
    batch_size = int(job_meta.get("batch_size") or cfg.embedding_batch_size)
    force_rebuild = bool(job_meta.get("force_rebuild", False))
    tok_cfg = TokenizerConfig(version=cfg.bm25_tokenizer_version)

    build_meta = db.scalar(
        select(IndexBuildMetadata).where(IndexBuildMetadata.job_id == job.id)
    )
    if build_meta is None:
        build_meta = IndexBuildMetadata(
            job_id=job.id,
            workspace_id=repo.workspace_id,
            repository_id=repo.id,
            commit_sha=repo.commit_sha,
            chunk_index_version=chunk_version,
            vector_index_version=vector_version,
            bm25_index_version=bm25_version,
            embedding_model=cfg.embedding_model,
            embedding_model_version=cfg.embedding_model_version,
            embedding_dim=cfg.embedding_dim,
            batch_size=batch_size,
            bm25_tokenizer_config=tok_cfg.to_dict(),
            reranker_config=_active_reranker_config(cfg),
        )
        db.add(build_meta)
        db.flush()

    active_embedder = embedder or get_embedder(cfg)
    if active_embedder.embedding_dim != cfg.embedding_dim:
        raise ValueError(
            f"Embedder dimension {active_embedder.embedding_dim} mismatches "
            f"configured embedding_dim={cfg.embedding_dim}."
        )

    try:
        _check_cancel(db, job)
        job.started_at = job.started_at or _utcnow()
        job.state = JobState.EMBEDDING.value
        job.progress_pct = 10
        job.error_code = None
        job.error_message = None
        repo.status = RepositoryStatus.INDEXING.value
        db.commit()

        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.EMBEDDING.value,
            progress_pct=10,
            message=f"Loading {active_embedder.model_name} and preparing chunk embeddings...",
        )

        # Strictly test-only deterministic failure injection (impossible in dev/prod)
        if (
            cfg.app_env == "test"
            and os.getenv("APP_ENV", "").strip().lower() == "test"
        ):
            fail_sentinel = os.getenv("REPOMIND_TEST_FAIL_INDEXING_SENTINEL", "").strip()
            if fail_sentinel and os.path.exists(fail_sentinel):
                raise RuntimeError("Injected test-only indexing failure")

        chunks = list(
            db.scalars(
                select(CodeChunk)
                .where(
                    CodeChunk.repository_id == repo.id,
                    CodeChunk.index_version == chunk_version,
                )
                .order_by(CodeChunk.file_path.asc(), CodeChunk.chunk_index.asc())
            ).all()
        )
        total_chunks = len(chunks)
        job.files_discovered = total_chunks
        build_meta.chunks_total = total_chunks

        if total_chunks == 0:
            raise ValueError("No code chunks found in the active chunk version to index.")

        # --- Milestone 4A: Batch Embedding Generation with Duplicate Prevention ---
        emb_start = time.perf_counter()

        # Build reusable vector cache by embedding_text_hash for matching model/version/dim
        reusable_vectors: dict[str, list[float]] = {}
        if not force_rebuild:
            for ch in chunks:
                if (
                    ch.embedding is not None
                    and ch.embedding_text_hash
                    and ch.embedding_model == active_embedder.model_name
                    and ch.embedding_model_version == active_embedder.model_version
                    and ch.embedding_dim == active_embedder.embedding_dim
                    and len(ch.embedding) == active_embedder.embedding_dim
                ):
                    reusable_vectors[ch.embedding_text_hash] = list(ch.embedding)

        chunks_to_embed: list[tuple[CodeChunk, str]] = []
        chunks_reused = 0
        now_embed = _utcnow()

        for ch in chunks:
            text_hash = compute_embedding_text_hash(ch.embedding_text)
            cached_vec = reusable_vectors.get(text_hash) if not force_rebuild else None
            if cached_vec is not None:
                ch.embedding = validate_and_normalize_vector(
                    cached_vec, expected_dim=active_embedder.embedding_dim
                )
                ch.embedding_text_hash = text_hash
                ch.embedding_model = active_embedder.model_name
                ch.embedding_model_version = active_embedder.model_version
                ch.embedding_dim = active_embedder.embedding_dim
                ch.vector_index_version = vector_version
                ch.embedded_at = ch.embedded_at or now_embed
                chunks_reused += 1
            else:
                chunks_to_embed.append((ch, text_hash))

        # Deduplicate identical embedding_text within the same batch so each unique text
        # is encoded only once even if multiple chunks share identical embedding_text
        unique_texts_order: list[str] = []
        hash_to_text: dict[str, str] = {}
        for ch, text_hash in chunks_to_embed:
            if text_hash not in hash_to_text:
                hash_to_text[text_hash] = ch.embedding_text
                unique_texts_order.append(text_hash)

        computed_by_hash: dict[str, list[float]] = {}
        total_unique = len(unique_texts_order)
        if total_unique > 0:
            for start_idx in range(0, total_unique, batch_size):
                _check_cancel(db, job)
                batch_hashes = unique_texts_order[start_idx : start_idx + batch_size]
                batch_texts = [hash_to_text[h] for h in batch_hashes]
                try:
                    batch_vecs = active_embedder.embed_passages(
                        batch_texts, batch_size=batch_size
                    )
                except EmbeddingModelError as exc:
                    raise TransientIngestionError(str(exc)) from exc

                for h, vec in zip(batch_hashes, batch_vecs, strict=True):
                    computed_by_hash[h] = validate_and_normalize_vector(
                        vec, expected_dim=active_embedder.embedding_dim
                    )

                done_unique = min(total_unique, start_idx + len(batch_hashes))
                pct = 10 + int((done_unique / max(1, total_unique)) * 60)
                job.files_scanned = chunks_reused + done_unique
                job.progress_pct = min(70, pct)
                db.commit()
                publish_job_event(
                    job_id=job.id,
                    repository_id=repo.id,
                    state=JobState.EMBEDDING.value,
                    progress_pct=job.progress_pct,
                    files_discovered=total_chunks,
                    files_scanned=job.files_scanned,
                    message=(
                        f"Embedded {done_unique}/{total_unique} unique chunks "
                        f"({chunks_reused} reused)..."
                    ),
                )

            now_written = _utcnow()
            for ch, text_hash in chunks_to_embed:
                ch.embedding = computed_by_hash[text_hash]
                ch.embedding_text_hash = text_hash
                ch.embedding_model = active_embedder.model_name
                ch.embedding_model_version = active_embedder.model_version
                ch.embedding_dim = active_embedder.embedding_dim
                ch.vector_index_version = vector_version
                ch.embedded_at = now_written

        embedding_duration_ms = int((time.perf_counter() - emb_start) * 1000)

        # --- Milestone 4C: Versioned, Atomically Published bm25s Lexical Index ---
        _check_cancel(db, job)
        job.state = JobState.BM25_INDEXING.value
        job.progress_pct = 75
        job.files_scanned = total_chunks
        db.commit()
        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.BM25_INDEXING.value,
            progress_pct=75,
            files_discovered=total_chunks,
            files_scanned=total_chunks,
            message="Building versioned bm25s lexical index in staging directory...",
        )

        bm25_start = time.perf_counter()
        bm25_docs = [
            BM25Document(
                chunk_id=str(ch.id),
                file_path=ch.file_path,
                branch=ch.branch,
                language=ch.language,
                symbol_name=ch.symbol_name,
                text=ch.embedding_text,
            )
            for ch in chunks
        ]
        repo_dir = _safe_repo_dir(repo.id, cfg)
        publish_res = build_and_publish_bm25_index(
            base_dir=repo_dir,
            repository_id=str(repo.id),
            commit_sha=repo.commit_sha,
            chunk_index_version=chunk_version,
            bm25_index_version=bm25_version,
            documents=bm25_docs,
            tokenizer_config=tok_cfg,
        )
        bm25_duration_ms = int((time.perf_counter() - bm25_start) * 1000)

        # --- Atomic DB Commit Switching Active Versions ---
        _check_cancel(db, job)
        now_done = _utcnow()
        reranker_cfg = _active_reranker_config(cfg)

        build_meta.chunks_embedded = len(chunks_to_embed)
        build_meta.chunks_reused = chunks_reused
        build_meta.bm25_docs_indexed = publish_res.doc_count
        build_meta.bm25_tokenizer_config = publish_res.tokenizer_config
        build_meta.reranker_config = reranker_cfg
        build_meta.embedding_duration_ms = embedding_duration_ms
        build_meta.bm25_duration_ms = bm25_duration_ms

        repo.embedding_model = active_embedder.model_name
        repo.embedding_model_version = active_embedder.model_version
        repo.embedding_dim = active_embedder.embedding_dim
        repo.vector_index_version = vector_version
        repo.embedded_chunk_count = total_chunks
        repo.bm25_index_version = publish_res.index_version
        repo.bm25_commit_sha = repo.commit_sha
        repo.bm25_index_path = publish_res.index_dir
        repo.bm25_tokenizer_config = publish_res.tokenizer_config
        repo.reranker_config = reranker_cfg
        repo.last_indexed_at = now_done
        repo.status = RepositoryStatus.READY.value

        job.state = JobState.COMPLETED.value
        job.progress_pct = 100
        job.completed_at = now_done
        job.metadata_json = {
            **job_meta,
            "milestone_reached": RepositoryStatus.READY.value,
            "chunks_embedded": len(chunks_to_embed),
            "chunks_reused": chunks_reused,
            "bm25_docs_indexed": publish_res.doc_count,
        }
        db.commit()

        # Safely prune retired BM25 versions only after DB commit succeeds
        prune_retired_bm25_versions(base_dir=repo_dir, active_version=publish_res.index_version)

        publish_job_event(
            job_id=job.id,
            repository_id=repo.id,
            state=JobState.COMPLETED.value,
            progress_pct=100,
            files_discovered=total_chunks,
            files_scanned=total_chunks,
            message=(
                f"Indexing complete: {total_chunks} chunks searchable "
                f"({len(chunks_to_embed)} embedded, {chunks_reused} reused)."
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
                    RepositoryStatus.READY.value
                    if repo.vector_index_version and repo.bm25_index_version
                    else RepositoryStatus.READY_FOR_EMBEDDING.value
                )
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.CANCELLED.value,
                progress_pct=job.progress_pct,
                message="Indexing job cancelled safely; existing index preserved.",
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
            if repo and not (repo.vector_index_version and repo.bm25_index_version):
                repo.status = RepositoryStatus.FAILED.value
            elif repo:
                repo.status = RepositoryStatus.READY.value
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.FAILED.value,
                progress_pct=job.progress_pct,
                message="Indexing failed.",
                error_message=safe_msg,
            )
            db.refresh(job)
            return job
        raise


def get_indexing_status(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    settings: Settings | None = None,
) -> IndexingStatusResponse:
    cfg = settings or get_settings()
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )
    meta = db.scalar(
        select(IndexBuildMetadata)
        .where(IndexBuildMetadata.repository_id == repo.id)
        .order_by(IndexBuildMetadata.created_at.desc())
        .limit(1)
    )
    latest_job = db.get(IndexingJob, meta.job_id) if meta else None
    reindex_required, reindex_reason = _evaluate_reindex_state(repo, cfg)

    return IndexingStatusResponse(
        repository_id=repo.id,
        repository_status=RepositoryStatus(repo.status),
        commit_sha=repo.commit_sha,
        chunk_index_version=repo.current_index_version,
        vector_index_version=repo.vector_index_version,
        bm25_index_version=repo.bm25_index_version,
        bm25_commit_sha=repo.bm25_commit_sha,
        bm25_tokenizer_config=dict(repo.bm25_tokenizer_config or {}),
        embedding_model=repo.embedding_model,
        embedding_model_version=repo.embedding_model_version,
        embedding_dim=repo.embedding_dim,
        configured_embedding_model=cfg.embedding_model,
        configured_embedding_model_version=cfg.embedding_model_version,
        configured_embedding_dim=cfg.embedding_dim,
        reindex_required=reindex_required,
        reindex_reason=reindex_reason,
        reranker_config=dict(repo.reranker_config or _active_reranker_config(cfg)),
        chunk_count=repo.chunk_count,
        embedded_chunk_count=repo.embedded_chunk_count,
        last_indexed_at=repo.last_indexed_at,
        latest_indexing_job=to_job_response(latest_job) if latest_job else None,
        metadata=to_index_build_meta_response(meta) if meta else None,
    )


def search_repository(
    db: Session,
    *,
    repo_id: UUID,
    user_id: UUID,
    request: RetrievalRequest,
    embedder: BaseEmbedder | None = None,
    reranker: BaseReranker | None = None,
    settings: Settings | None = None,
) -> RetrievalResponse:
    """Execute vector, bm25, hybrid (RRF), or hybrid_reranked search with strict isolation."""
    cfg = settings or get_settings()
    total_start = time.perf_counter()
    repo = get_repository_for_user(
        db, repo_id=repo_id, user_id=user_id, min_role=WorkspaceRole.VIEWER
    )

    if not repo.current_index_version or repo.chunk_count == 0:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="REPOSITORY_NOT_INDEXED",
            message="Parse and index this repository before searching.",
        )

    query = request.query.strip()
    if not query:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EMPTY_QUERY",
            message="Search query cannot be blank.",
        )

    # Resolve explicit reranker override vs mode
    should_rerank = (
        request.enable_reranker
        if request.enable_reranker is not None
        else (request.mode == "hybrid_reranked")
    )
    uses_dense = request.mode in ("vector", "hybrid", "hybrid_reranked")
    uses_bm25 = request.mode in ("bm25", "hybrid", "hybrid_reranked")

    if uses_dense:
        if not repo.vector_index_version or repo.embedded_chunk_count == 0:
            raise APIError(
                status_code=status.HTTP_409_CONFLICT,
                code="VECTOR_INDEX_NOT_READY",
                message="Vector embeddings have not been built for this repository yet.",
            )
        if (
            repo.embedding_model != cfg.embedding_model
            or repo.embedding_model_version != cfg.embedding_model_version
            or repo.embedding_dim != cfg.embedding_dim
        ):
            raise APIError(
                status_code=status.HTTP_409_CONFLICT,
                code="REINDEX_REQUIRED",
                message=(
                    "Repository embeddings were built with an incompatible model or dimension "
                    f"({repo.embedding_model}@{repo.embedding_model_version}, "
                    f"dim={repo.embedding_dim}). Reindex before running vector search."
                ),
            )

    filters = RetrievalFilters(
        branch=request.filters.branch,
        languages=tuple(lang.strip().lower() for lang in request.filters.languages if lang.strip()),
        files=tuple(f.strip() for f in request.filters.file_paths if f.strip()),
        path_prefix=(request.filters.path_prefix or "").strip() or None,
    )

    warnings: list[str] = []
    embed_ms = 0.0
    vector_ms = 0.0
    bm25_ms = 0.0
    rrf_ms = 0.0
    rerank_ms = 0.0

    dense_hits = []
    lexical_hits = []

    # 1. Dense pgvector search
    if uses_dense:
        active_embedder = embedder or get_embedder(cfg)
        t0 = time.perf_counter()
        try:
            query_vector = active_embedder.embed_query(query)
        except EmbeddingModelError as exc:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="EMBEDDING_MODEL_UNAVAILABLE",
                message=str(exc),
            ) from exc
        embed_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        dense_hits = search_dense_vectors(
            db,
            repository_id=repo.id,
            workspace_id=repo.workspace_id,
            chunk_index_version=repo.current_index_version,
            embedding_model=cfg.embedding_model,
            embedding_model_version=cfg.embedding_model_version,
            embedding_dim=cfg.embedding_dim,
            query_vector=query_vector,
            top_k=request.candidate_limit,
            filters=filters,
        )
        vector_ms = (time.perf_counter() - t1) * 1000.0

    # 2. Versioned BM25S lexical search (with safe fallback)
    if uses_bm25:
        t2 = time.perf_counter()
        bm25_outcome = search_bm25_index(
            repository_id=str(repo.id),
            index_version=repo.bm25_index_version,
            index_dir=repo.bm25_index_path,
            query=query,
            top_k=request.candidate_limit,
            branch=filters.branch,
            languages=filters.languages,
            files=filters.files,
            path_prefix=filters.path_prefix,
        )
        bm25_ms = (time.perf_counter() - t2) * 1000.0
        lexical_hits = bm25_outcome.hits
        if not bm25_outcome.index_available and bm25_outcome.fallback_reason:
            warnings.append(bm25_outcome.fallback_reason)

    # 3. Candidate Assembly & Reciprocal Rank Fusion
    t3 = time.perf_counter()
    if request.mode == "vector":
        candidates = [
            FusedCandidate(
                chunk_id=h.chunk_id,
                vector_score=round(h.similarity, 4),
                vector_rank=h.rank,
            )
            for h in dense_hits
        ]
    elif request.mode == "bm25":
        candidates = [
            FusedCandidate(
                chunk_id=h.chunk_id,
                bm25_score=round(h.score, 4),
                bm25_rank=h.rank,
            )
            for h in lexical_hits
        ]
    else:
        candidates = reciprocal_rank_fusion(
            dense_hits,
            lexical_hits,
            rrf_k=request.rrf_k,
            limit=max(request.rerank_candidate_limit, request.top_k * 2),
        )
        for cand in candidates:
            if cand.vector_score is not None:
                cand.vector_score = round(cand.vector_score, 4)
            if cand.bm25_score is not None:
                cand.bm25_score = round(cand.bm25_score, 4)
            if cand.rrf_score is not None:
                cand.rrf_score = round(cand.rrf_score, 6)
    rrf_ms = (time.perf_counter() - t3) * 1000.0

    total_candidates = len(candidates)

    # Hydrate chunk rows strictly scoped to this workspace + repository + active version
    candidate_uuids = [UUID(c.chunk_id) for c in candidates]
    chunks_by_id: dict[str, CodeChunk] = {}
    if candidate_uuids:
        rows = db.scalars(
            select(CodeChunk).where(
                CodeChunk.id.in_(candidate_uuids),
                CodeChunk.repository_id == repo.id,
                CodeChunk.workspace_id == repo.workspace_id,
                CodeChunk.index_version == repo.current_index_version,
            )
        ).all()
        chunks_by_id = {str(ch.id): ch for ch in rows}

    # 4. Optional Cross-Encoder Reranking
    reranker_applied = False
    effective_mode: RetrievalMode = request.mode
    if should_rerank and candidates and chunks_by_id:
        active_reranker = reranker or get_reranker(cfg)
        texts_by_id = {cid: ch.embedding_text for cid, ch in chunks_by_id.items()}
        t4 = time.perf_counter()
        try:
            candidates = rerank_candidates(
                query=query,
                candidates=candidates,
                texts_by_chunk_id=texts_by_id,
                reranker=active_reranker,
                candidate_limit=request.rerank_candidate_limit,
            )
            reranker_applied = True
            if effective_mode == "hybrid":
                effective_mode = "hybrid_reranked"
        except RerankerModelError as exc:
            warnings.append(
                f"Cross-Encoder reranker unavailable ({exc}); returned pre-rerank results."
            )
            if effective_mode == "hybrid_reranked":
                effective_mode = "hybrid"
        rerank_ms = (time.perf_counter() - t4) * 1000.0
    elif not should_rerank and effective_mode == "hybrid_reranked":
        effective_mode = "hybrid"

    # 5. Deduplication & Final Top-K Selection
    final_candidates = deduplicate_ranked_chunks(
        candidates, chunks_by_id, limit=request.top_k
    )

    results: list[RetrievedCodeChunk] = []
    for idx, cand in enumerate(final_candidates, start=1):
        ch = chunks_by_id[cand.chunk_id]
        raw_sids = list(ch.symbol_ids or [])
        if not raw_sids and ch.symbol_id is not None:
            raw_sids = [str(ch.symbol_id)]
        sources: list[RetrievalSource] = []
        if cand.vector_rank is not None:
            sources.append("vector")
        if cand.bm25_rank is not None:
            sources.append("bm25")
        results.append(
            RetrievedCodeChunk(
                chunk_id=ch.id,
                file_id=ch.file_id,
                file_path=ch.file_path,
                language=ch.language,
                symbol_name=ch.symbol_name,
                start_line=ch.start_line,
                end_line=ch.end_line,
                content=ch.content,
                rank=idx,
                retrieval_sources=sources,
                dense_score=cand.vector_score,
                bm25_score=cand.bm25_score,
                rrf_score=cand.rrf_score,
                rerank_score=cand.rerank_score,
                branch=ch.branch,
                chunk_type=ch.chunk_type,
                symbol_ids=[UUID(str(sid)) for sid in raw_sids],
                parent_symbol=ch.parent_symbol,
                token_count=ch.token_count,
                citation_location=_citation_location(ch.file_path, ch.start_line, ch.end_line),
                contains_redacted_secrets=ch.contains_redacted_secrets,
                vector_rank=cand.vector_rank,
                bm25_rank=cand.bm25_rank,
            )
        )

    total_ms = round((time.perf_counter() - total_start) * 1000.0, 2)

    return RetrievalResponse(
        query=query,
        mode=request.mode,
        results=results,
        candidate_count=total_candidates,
        latency_ms=total_ms,
        embedding_model=repo.embedding_model or cfg.embedding_model,
        embedding_dimensions=repo.embedding_dim or cfg.embedding_dim,
        vector_index_version=repo.vector_index_version or "",
        bm25_index_version=repo.bm25_index_version or "",
        effective_mode=effective_mode,
        timings_ms=SearchTimingsMs(
            embed_ms=round(embed_ms, 2),
            vector_ms=round(vector_ms, 2),
            bm25_ms=round(bm25_ms, 2),
            rrf_ms=round(rrf_ms, 2),
            rerank_ms=round(rerank_ms, 2),
            total_ms=total_ms,
        ),
        warnings=warnings,
        commit_sha=repo.commit_sha,
        current_index_version=repo.current_index_version,
        embedding_model_version=repo.embedding_model_version,
        reranker_model=cfg.reranker_model,
        reranker_applied=reranker_applied,
    )
