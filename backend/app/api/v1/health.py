"""Health (liveness) and readiness endpoints for RepoMind."""

from fastapi import APIRouter, Response, status

from app.core.config import get_settings
from app.schemas.health import HealthResponse, ReadinessResponse
from app.services.health_service import evaluate_readiness

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse, summary="Service liveness check")
def get_health() -> HealthResponse:
    """Fast liveness probe confirming the FastAPI process is up."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service="repomind-backend",
        version=settings.app_version,
        environment=settings.app_env,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Infrastructure readiness check (PostgreSQL, pgvector, Redis, Celery)",
)
def get_readiness(response: Response) -> ReadinessResponse:
    """Verify PostgreSQL, pgvector, Redis, and Celery worker connectivity."""
    report = evaluate_readiness()
    if report.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
