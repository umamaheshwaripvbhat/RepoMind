"""Connectivity checks for PostgreSQL, pgvector, Redis 7, and Celery workers.

Used by GET /api/v1/ready to verify every infrastructure dependency in Stage 0
without exposing secrets or raw stack traces.
"""

import logging
import time

import redis
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import engine
from app.schemas.health import DependencyCheck, ReadinessChecks, ReadinessResponse, RuntimeMetadata
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def check_database_and_pgvector() -> tuple[DependencyCheck, DependencyCheck]:
    """Verify PostgreSQL connectivity and confirm the pgvector extension is enabled."""
    start = time.perf_counter()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            latency_ms = int((time.perf_counter() - start) * 1000)

            ext_row = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()

        db_check = DependencyCheck(status="ok", latency_ms=latency_ms)
        if ext_row and ext_row[0]:
            pgvector_check = DependencyCheck(status="ok", version=str(ext_row[0]))
        else:
            pgvector_check = DependencyCheck(
                status="error",
                detail="pgvector extension is not installed; run `alembic upgrade head`.",
            )
        return db_check, pgvector_check
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", exc.__class__.__name__)
        return (
            DependencyCheck(status="error", detail="PostgreSQL connection unavailable."),
            DependencyCheck(status="error", detail="Skipped because database is unreachable."),
        )


def check_redis() -> DependencyCheck:
    """Verify Redis 7 broker/stream store connectivity via PING."""
    settings = get_settings()
    start = time.perf_counter()
    client = redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        if client.ping():
            latency_ms = int((time.perf_counter() - start) * 1000)
            return DependencyCheck(status="ok", latency_ms=latency_ms)
        return DependencyCheck(status="error", detail="Redis did not respond to PING.")
    except Exception as exc:
        logger.warning("Redis readiness check failed: %s", exc.__class__.__name__)
        return DependencyCheck(status="error", detail="Redis connection unavailable.")
    finally:
        client.close()


def check_celery() -> DependencyCheck:
    """Verify at least one Celery worker responds to broker inspect ping."""
    start = time.perf_counter()
    try:
        inspector = celery_app.control.inspect(timeout=1.5)
        replies = inspector.ping() if inspector else None
        latency_ms = int((time.perf_counter() - start) * 1000)
        if replies:
            return DependencyCheck(
                status="ok",
                latency_ms=latency_ms,
                workers=len(replies),
            )
        return DependencyCheck(
            status="error",
            latency_ms=latency_ms,
            workers=0,
            detail="No active Celery workers responded to ping.",
        )
    except Exception as exc:
        logger.warning("Celery readiness check failed: %s", exc.__class__.__name__)
        return DependencyCheck(
            status="error",
            workers=0,
            detail="Celery broker or worker inspection unavailable.",
        )


def evaluate_readiness() -> ReadinessResponse:
    """Run all Stage 0 dependency checks and return a structured readiness report."""
    settings = get_settings()
    db_check, pgvector_check = check_database_and_pgvector()
    redis_check = check_redis()
    celery_check = check_celery()

    checks = ReadinessChecks(
        database=db_check,
        pgvector=pgvector_check,
        redis=redis_check,
        celery=celery_check,
    )

    all_ok = all(
        check.status == "ok"
        for check in (db_check, pgvector_check, redis_check, celery_check)
    )

    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        checks=checks,
        runtime=RuntimeMetadata(**settings.safe_runtime_summary()),
    )
