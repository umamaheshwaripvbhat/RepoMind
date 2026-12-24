"""Celery background tasks for connectivity, repository ingestion, and disk cleanup."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

from app.core.database import SessionLocal
from app.core.secret_scanner import redact_secrets_in_text
from app.models.graph import GraphBuildJob, GraphBuildStatus
from app.models.repository import IndexingJob, JobState, Repository, RepositoryStatus
from app.services.chat_service import execute_chat_run
from app.services.graph import execute_graph_build_job
from app.services.impact import execute_impact_analysis_job
from app.services.indexing_service import execute_indexing_job
from app.services.job_events import publish_job_event
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import (
    TransientIngestionError,
    execute_ingestion_job,
    remove_repository_storage,
)
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.workers.tasks.ping")
def ping(echo: str = "pong") -> dict[str, str]:
    """Minimal roundtrip task used to confirm Celery worker connectivity."""
    return {
        "status": "ok",
        "echo": echo,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


@celery_app.task(
    bind=True,
    name="app.workers.tasks.ingest_repository_task",
    acks_late=True,
    soft_time_limit=300,
    time_limit=360,
    max_retries=2,
)
def ingest_repository_task(self, job_id: str) -> dict[str, str | int]:
    """Execute Stage 2 GitHub/ZIP ingestion, secret scanning, and file inventory in Celery."""
    parsed_job_id = UUID(job_id)
    db = SessionLocal()
    try:
        job = execute_ingestion_job(db, job_id=parsed_job_id)
        return {
            "job_id": str(job.id),
            "state": job.state,
            "progress_pct": job.progress_pct,
        }
    except TransientIngestionError as exc:
        job = db.get(IndexingJob, parsed_job_id)
        if job is not None:
            if self.request.retries < job.max_retries:
                job.retry_count = self.request.retries + 1
                safe_exc = redact_secrets_in_text(str(exc))
                retry_msg = (
                    f"Transient error; retrying ({job.retry_count}/{job.max_retries}): {safe_exc}"
                )
                job.error_message = retry_msg[:300]
                db.commit()
                publish_job_event(
                    job_id=job.id,
                    repository_id=job.repository_id,
                    state=JobState.QUEUED.value,
                    progress_pct=0,
                    message=(
                        f"Transient error detected; retry "
                        f"{job.retry_count}/{job.max_retries} scheduled."
                    ),
                )
                countdown = 5 * (2**self.request.retries)
                raise self.retry(exc=exc, countdown=countdown) from exc

            now = datetime.now(UTC)
            job.state = JobState.FAILED.value
            job.error_code = "TRANSIENT_RETRIES_EXHAUSTED"
            job.error_message = redact_secrets_in_text(str(exc))[:300]
            job.completed_at = now
            repo = db.get(Repository, job.repository_id)
            if repo is not None:
                repo.status = RepositoryStatus.FAILED.value
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.FAILED.value,
                progress_pct=job.progress_pct,
                message="Ingestion failed after maximum retries.",
                error_message=job.error_message,
            )
            return {
                "job_id": str(job.id),
                "state": job.state,
                "progress_pct": job.progress_pct,
            }
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.parse_repository_task",
    acks_late=True,
    soft_time_limit=300,
    time_limit=360,
    max_retries=2,
)
def parse_repository_task(self, job_id: str) -> dict[str, str | int]:
    """Execute Stage 3 Tree-sitter AST parsing and AST-aware code chunking in Celery."""
    parsed_job_id = UUID(job_id)
    db = SessionLocal()
    try:
        job = execute_parsing_job(db, job_id=parsed_job_id)
        return {
            "job_id": str(job.id),
            "state": job.state,
            "progress_pct": job.progress_pct,
        }
    except TransientIngestionError as exc:
        job = db.get(IndexingJob, parsed_job_id)
        if job is not None:
            if self.request.retries < job.max_retries:
                job.retry_count = self.request.retries + 1
                safe_exc = redact_secrets_in_text(str(exc))
                job.error_message = (
                    f"Transient parse error; retrying ({job.retry_count}/{job.max_retries}): "
                    f"{safe_exc}"
                )[:300]
                db.commit()
                publish_job_event(
                    job_id=job.id,
                    repository_id=job.repository_id,
                    state=JobState.QUEUED.value,
                    progress_pct=0,
                    message=(
                        f"Transient parse error; retry "
                        f"{job.retry_count}/{job.max_retries} scheduled."
                    ),
                )
                countdown = 5 * (2**self.request.retries)
                raise self.retry(exc=exc, countdown=countdown) from exc

            now = datetime.now(UTC)
            job.state = JobState.FAILED.value
            job.error_code = "PARSE_RETRIES_EXHAUSTED"
            job.error_message = redact_secrets_in_text(str(exc))[:300]
            job.completed_at = now
            repo = db.get(Repository, job.repository_id)
            if repo is not None and not repo.current_index_version:
                repo.status = RepositoryStatus.FAILED.value
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.FAILED.value,
                progress_pct=job.progress_pct,
                message="Parsing failed after maximum retries.",
                error_message=job.error_message,
            )
            return {
                "job_id": str(job.id),
                "state": job.state,
                "progress_pct": job.progress_pct,
            }
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.index_repository_task",
    acks_late=True,
    soft_time_limit=600,
    time_limit=660,
    max_retries=2,
)
def index_repository_task(self, job_id: str) -> dict[str, str | int]:
    """Execute Stage 4 BGE embeddings, pgvector storage, and versioned bm25s build in Celery."""
    parsed_job_id = UUID(job_id)
    db = SessionLocal()
    try:
        job = execute_indexing_job(db, job_id=parsed_job_id)
        return {
            "job_id": str(job.id),
            "state": job.state,
            "progress_pct": job.progress_pct,
        }
    except TransientIngestionError as exc:
        job = db.get(IndexingJob, parsed_job_id)
        if job is not None:
            if self.request.retries < job.max_retries:
                job.retry_count = self.request.retries + 1
                safe_exc = redact_secrets_in_text(str(exc))
                job.error_message = (
                    f"Transient indexing error; retrying ({job.retry_count}/{job.max_retries}): "
                    f"{safe_exc}"
                )[:300]
                db.commit()
                publish_job_event(
                    job_id=job.id,
                    repository_id=job.repository_id,
                    state=JobState.QUEUED.value,
                    progress_pct=0,
                    message=(
                        f"Transient indexing error; retry "
                        f"{job.retry_count}/{job.max_retries} scheduled."
                    ),
                )
                countdown = 5 * (2**self.request.retries)
                raise self.retry(exc=exc, countdown=countdown) from exc

            now = datetime.now(UTC)
            job.state = JobState.FAILED.value
            job.error_code = "INDEX_RETRIES_EXHAUSTED"
            job.error_message = redact_secrets_in_text(str(exc))[:300]
            job.completed_at = now
            repo = db.get(Repository, job.repository_id)
            if repo is not None and not (repo.vector_index_version and repo.bm25_index_version):
                repo.status = RepositoryStatus.FAILED.value
            elif repo is not None:
                repo.status = RepositoryStatus.READY.value
            db.commit()
            publish_job_event(
                job_id=job.id,
                repository_id=job.repository_id,
                state=JobState.FAILED.value,
                progress_pct=job.progress_pct,
                message="Indexing failed after maximum retries.",
                error_message=job.error_message,
            )
            return {
                "job_id": str(job.id),
                "state": job.state,
                "progress_pct": job.progress_pct,
            }
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.build_repository_graph_task",
    acks_late=True,
    soft_time_limit=420,
    time_limit=480,
    max_retries=2,
)
def build_repository_graph_task(self, job_id: str) -> dict[str, str | int]:
    """Build, validate, persist, and atomically publish a Stage 6 architecture graph."""
    parsed_job_id = UUID(job_id)
    db = SessionLocal()
    try:
        job = execute_graph_build_job(db, job_id=parsed_job_id)
        return {
            "job_id": str(job.id),
            "status": job.status,
            "progress_pct": job.progress_pct,
        }
    except TransientIngestionError as exc:
        job = db.get(GraphBuildJob, parsed_job_id)
        if job is not None:
            if self.request.retries < job.max_retries:
                job.retry_count = self.request.retries + 1
                safe_exc = redact_secrets_in_text(str(exc))
                job.error_message = (
                    f"Transient graph error; retrying ({job.retry_count}/{job.max_retries}): "
                    f"{safe_exc}"
                )[:300]
                job.status = GraphBuildStatus.QUEUED.value
                job.current_stage = GraphBuildStatus.QUEUED.value
                db.commit()
                countdown = 5 * (2**self.request.retries)
                raise self.retry(exc=exc, countdown=countdown) from exc

            job.status = GraphBuildStatus.FAILED.value
            job.current_stage = GraphBuildStatus.FAILED.value
            job.error_code = "GRAPH_RETRIES_EXHAUSTED"
            job.error_message = redact_secrets_in_text(str(exc))[:300]
            job.completed_at = datetime.now(UTC)
            db.commit()
            return {
                "job_id": str(job.id),
                "status": job.status,
                "progress_pct": job.progress_pct,
            }
        raise
    finally:
        db.close()


@celery_app.task(
    name="app.workers.tasks.execute_chat_run_task",
    acks_late=True,
    soft_time_limit=180,
    time_limit=210,
)
def execute_chat_run_task(run_id: str) -> dict[str, str]:
    """Execute a durable Stage 5 RAG chat run on the dedicated `chat` queue."""
    parsed_run_id = UUID(run_id)
    db = SessionLocal()
    try:
        run = execute_chat_run(db, run_id=parsed_run_id)
        return {
            "run_id": str(run.id),
            "status": run.status,
            "llm_provider": run.llm_provider,
            "llm_model": run.llm_model,
        }
    finally:
        db.close()


@celery_app.task(
    name="app.workers.tasks.run_change_impact_analysis_task",
    acks_late=True,
    soft_time_limit=300,
    time_limit=360,
)
def run_change_impact_analysis_task(analysis_id: str) -> dict[str, str | int]:
    """Execute Stage 7 Change-Impact Analysis asynchronously on the `indexing` queue."""
    parsed_id = UUID(analysis_id)
    db = SessionLocal()
    try:
        analysis = execute_impact_analysis_job(db, analysis_id=parsed_id)
        return {
            "analysis_id": str(analysis.id),
            "status": analysis.status,
            "progress_pct": analysis.progress_pct,
        }
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.cleanup_repository_storage_task")
def cleanup_repository_storage_task(storage_path: str) -> dict[str, str]:
    """Delete any remaining repository files from the shared workspace volume."""
    remove_repository_storage(storage_path)
    return {"status": "cleaned", "storage_path": storage_path}
