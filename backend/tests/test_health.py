"""Stage 0 backend tests: liveness, readiness, Celery task, config hygiene, and Docker Compose."""

from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app
from app.schemas.health import DependencyCheck
from app.workers.celery_app import celery_app
from app.workers.tasks import ping

client = TestClient(app)


def test_health_endpoint_returns_ok_and_request_id() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.headers.get("X-Request-ID", "").startswith("req_")

    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "repomind-backend"
    assert "gemini_api_key" not in str(body).lower()
    assert "jwt_secret" not in str(body).lower()


def test_readiness_returns_200_when_all_dependencies_are_healthy() -> None:
    ok_db = DependencyCheck(status="ok", latency_ms=3)
    ok_pgvector = DependencyCheck(status="ok", version="0.8.0")
    ok_redis = DependencyCheck(status="ok", latency_ms=1)
    ok_celery = DependencyCheck(status="ok", latency_ms=12, workers=1)

    with (
        patch(
            "app.services.health_service.check_database_and_pgvector",
            return_value=(ok_db, ok_pgvector),
        ),
        patch("app.services.health_service.check_redis", return_value=ok_redis),
        patch("app.services.health_service.check_celery", return_value=ok_celery),
    ):
        response = client.get("/api/v1/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["pgvector"]["version"] == "0.8.0"
    assert body["checks"]["celery"]["workers"] == 1
    assert body["runtime"]["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert body["runtime"]["embedding_dim"] == 384
    assert body["runtime"]["llm_primary_provider"] == "gemini"


def test_readiness_returns_503_when_dependency_is_unavailable() -> None:
    err_db = DependencyCheck(status="error", detail="PostgreSQL connection unavailable.")
    err_pgvector = DependencyCheck(
        status="error",
        detail="Skipped because database is unreachable.",
    )
    ok_redis = DependencyCheck(status="ok", latency_ms=2)
    err_celery = DependencyCheck(status="error", workers=0, detail="No active Celery workers.")

    with (
        patch(
            "app.services.health_service.check_database_and_pgvector",
            return_value=(err_db, err_pgvector),
        ),
        patch("app.services.health_service.check_redis", return_value=ok_redis),
        patch("app.services.health_service.check_celery", return_value=err_celery),
    ):
        response = client.get("/api/v1/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["status"] == "error"
    assert body["checks"]["redis"]["status"] == "ok"


def test_celery_ping_task_executes_cleanly() -> None:
    celery_app.conf.task_always_eager = True
    try:
        result = ping.delay("stage0").get(timeout=5)
        assert result["status"] == "ok"
        assert result["echo"] == "stage0"
        assert "timestamp" in result
    finally:
        celery_app.conf.task_always_eager = False


def test_settings_never_expose_secrets_in_runtime_summary() -> None:
    settings = Settings(
        gemini_api_key="AIza-test-secret-key",
        openai_api_key="sk-test-secret-key",
        jwt_secret_key="super-secret-jwt-key",
    )
    summary = settings.safe_runtime_summary()
    serialized = str(summary)
    assert "AIza-test-secret-key" not in serialized
    assert "sk-test-secret-key" not in serialized
    assert "super-secret-jwt-key" not in serialized
    assert summary["embedding_dim"] == 384


def test_docker_compose_defines_all_five_services_and_persistent_volumes() -> None:
    compose_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    assert set(compose["services"].keys()) == {"db", "redis", "backend", "worker", "frontend"}
    assert set(compose["volumes"].keys()) == {
        "postgres_data",
        "redis_data",
        "repo_workspaces",
        "hf_cache",
    }
    assert compose["services"]["db"]["image"] == "pgvector/pgvector:pg16"
    assert compose["services"]["redis"]["image"] == "redis:7-alpine"
    assert "mem_limit" in compose["services"]["worker"]
    assert "concurrency" in compose["services"]["worker"]["command"]


def test_cors_allows_frontend_origin_with_credentials() -> None:
    response = client.get(
        "/api/v1/health",
        headers={"Origin": "http://localhost:3000"},
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert response.headers.get("access-control-allow-credentials") == "true"
