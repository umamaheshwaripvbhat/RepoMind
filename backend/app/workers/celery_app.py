"""Celery application configuration for RepoMind background workers.

Why Celery + Redis?
Long-running tasks (repository cloning, Tree-sitter parsing, embedding batches,
bm25s indexing, graph building, durable chat execution, and RAG evaluations)
must run outside FastAPI so web requests stay responsive.

Conservative laptop-safe defaults:
- worker_prefetch_multiplier=1 prevents one slow ML/indexing job from hogging tasks.
- task_acks_late=True ensures tasks are redelivered if a worker crashes mid-flight.
- Dedicated queues (`default`, `indexing`, `chat`, `evals`) keep fast chat runs
  isolated from heavy indexing jobs when scaled later.
"""

from celery import Celery
from kombu import Queue

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "repomind",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_default_queue="default",
    task_queues=(
        Queue("default"),
        Queue("indexing"),
        Queue("chat"),
        Queue("evals"),
    ),
    task_routes={
        "app.workers.tasks.ping": {"queue": "default"},
        "app.workers.tasks.ingest_repository_task": {"queue": "indexing"},
        "app.workers.tasks.parse_repository_task": {"queue": "indexing"},
        "app.workers.tasks.index_repository_task": {"queue": "indexing"},
        "app.workers.tasks.build_repository_graph_task": {"queue": "indexing"},
        "app.workers.tasks.run_change_impact_analysis_task": {"queue": "indexing"},
        "app.workers.tasks.execute_chat_run_task": {"queue": "chat"},
        "app.workers.tasks.cleanup_repository_storage_task": {"queue": "default"},
    },
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=settings.celery_max_tasks_per_child,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)
