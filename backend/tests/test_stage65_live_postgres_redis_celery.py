"""Live PostgreSQL 16 + pgvector + Redis 7 + real Celery worker integration tests.

These tests NEVER substitute SQLite or FakeRedis.
- In CI (`REQUIRE_LIVE_INFRA=1`), missing `TEST_DATABASE_URL` or `TEST_REDIS_URL`
  causes a hard test failure rather than a silent skip.
- Locally (when `REQUIRE_LIVE_INFRA` is unset and Docker/Postgres/Redis are absent),
  tests skip with an explicit environmental explanation.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import redis
from sqlalchemy import create_engine, text

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "").strip()
REQUIRE_LIVE_INFRA = os.getenv("REQUIRE_LIVE_INFRA", "").strip() == "1"

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _require_postgres() -> None:
    if not TEST_DATABASE_URL or not TEST_DATABASE_URL.startswith("postgresql"):
        msg = (
            "Live PostgreSQL 16 + pgvector integration test requires TEST_DATABASE_URL "
            "(e.g., postgresql+psycopg://repomind_test:repomind_test_password@localhost:5432/repomind_test)."
        )
        if REQUIRE_LIVE_INFRA:
            pytest.fail(f"REQUIRE_LIVE_INFRA=1: {msg}")
        pytest.skip(msg)


def _require_redis() -> None:
    if not TEST_REDIS_URL:
        msg = (
            "Live Redis 7 + Celery worker integration test requires TEST_REDIS_URL "
            "(e.g., redis://localhost:6379/5)."
        )
        if REQUIRE_LIVE_INFRA:
            pytest.fail(f"REQUIRE_LIVE_INFRA=1: {msg}")
        pytest.skip(msg)


def _clear_test_rate_limits() -> None:
    """Clear test-only Redis rate-limit counters so back-to-back CI runs do not hit 429."""
    r = redis.Redis.from_url(TEST_REDIS_URL, socket_connect_timeout=2, decode_responses=True)
    try:
        keys = list(r.scan_iter(match="ratelimit:*"))
        if keys:
            r.delete(*keys)
    finally:
        r.close()


@contextmanager
def _temporary_env(overrides: dict[str, str]) -> Iterator[None]:
    """Set environment variables for the duration of a test and restore cleanly."""
    previous: dict[str, str | None] = {k: os.environ.get(k) for k in overrides}
    try:
        for key, value in overrides.items():
            os.environ[key] = value
        from app.core.config import get_settings
        from app.rag.embedder import clear_embedder_cache

        get_settings.cache_clear()
        clear_embedder_cache()
        yield
    finally:
        for key, old_value in previous.items():
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value
        from app.core.config import get_settings
        from app.rag.embedder import clear_embedder_cache

        get_settings.cache_clear()
        clear_embedder_cache()


def _make_sample_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "app/auth.py",
            (
                "class AuthService:\n"
                "    def verify_token(self, token: str) -> bool:\n"
                "        return token.startswith('rm_')\n\n"
                "def authenticate_user(email: str, password: str) -> bool:\n"
                "    svc = AuthService()\n"
                "    return svc.verify_token(password)\n"
            ),
        )
        zf.writestr(
            "app/routes.py",
            (
                "from app.auth import authenticate_user\n\n"
                "def login_handler(email: str, password: str) -> dict:\n"
                "    ok = authenticate_user(email, password)\n"
                "    return {'authenticated': ok}\n"
            ),
        )
    return buf.getvalue()


def _configured_worker_queues() -> list[str]:
    """Derive all queues referenced by celery_app task_routes and task_queues."""
    from app.workers.celery_app import celery_app

    queues = {q.name for q in (celery_app.conf.task_queues or ())}
    for route_cfg in (celery_app.conf.task_routes or {}).values():
        if isinstance(route_cfg, dict) and route_cfg.get("queue"):
            queues.add(str(route_cfg["queue"]))
    queues.add("default")
    return sorted(queues)


def _spawn_live_celery_worker(env: dict[str, str], queues: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "app.workers.celery_app:celery_app",
            "worker",
            "--loglevel=warning",
            "--concurrency=1",
            f"--queues={','.join(queues)}",
            "--pool=solo",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _wait_for_worker_ready(
    worker: subprocess.Popen[bytes], *, timeout_seconds: float = 30.0
) -> dict[str, str]:
    """Actively poll Celery worker readiness via a real broker-dispatched ping task."""
    from app.workers.tasks import ping

    deadline = time.monotonic() + timeout_seconds
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if worker.poll() is not None:
            stdout, stderr = worker.communicate(timeout=5)
            raise RuntimeError(
                f"Celery worker exited prematurely (rc={worker.returncode}).\n"
                f"STDOUT:\n{stdout.decode('utf-8', errors='replace')}\n"
                f"STDERR:\n{stderr.decode('utf-8', errors='replace')}"
            )
        try:
            async_result = ping.apply_async(
                kwargs={"echo": "stage65-worker-ready"},
                queue="default",
            )
            payload = async_result.get(timeout=4)
            if payload.get("status") == "ok" and payload.get("echo") == "stage65-worker-ready":
                return payload
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise TimeoutError(
        f"Celery worker did not become ready within {timeout_seconds}s: {last_err}"
    )


def _stop_worker(worker: subprocess.Popen[bytes]) -> None:
    if worker.poll() is None:
        worker.terminate()
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=5)


def test_live_postgresql_16_alembic_migrations_pgvector_hnsw_and_graph_tables() -> None:
    """Verify PostgreSQL 16 server version, fresh Alembic upgrade->head, pgvector & graph tables."""
    _require_postgres()
    env = dict(os.environ)
    env["DATABASE_URL"] = TEST_DATABASE_URL

    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"alembic upgrade head failed:\n{res.stdout}\n{res.stderr}"

    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            # Explicitly assert PostgreSQL 16
            version_num = int(conn.execute(text("SHOW server_version_num")).scalar() or 0)
            version_str = str(conn.execute(text("SELECT version()")).scalar() or "")
            assert 160000 <= version_num < 170000, (
                f"Expected PostgreSQL 16.x, got server_version_num={version_num} ({version_str})"
            )
            assert "PostgreSQL 16" in version_str, version_str

            # Verify pgvector extension is installed
            ext = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar()
            assert ext is not None, "pgvector extension must be installed"

            # Verify cosine distance operator <=> works on 384-dim pgvector vectors
            vec_expr = (
                "('[' || array_to_string(array_fill(1.0::real, ARRAY[384]), ',') || ']')"
                "::vector(384)"
            )
            dist = conn.execute(text(f"SELECT {vec_expr} <=> {vec_expr}")).scalar()
            assert dist == pytest.approx(0.0, abs=1e-5)

            # Verify Stage 0–6 core tables exist in real PostgreSQL
            tables = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            for required in (
                "users",
                "workspaces",
                "repositories",
                "repository_files",
                "code_symbols",
                "code_chunks",
                "conversations",
                "chat_runs",
                "chat_citations",
                "chat_run_metrics",
                "graph_index_versions",
                "graph_build_jobs",
                "graph_nodes",
                "graph_edges",
                "change_impact_analyses",
                "change_impact_items",
                "change_impact_test_recommendations",
                "change_impact_api_endpoints",
            ):
                assert required in tables, f"Missing PostgreSQL table: {required}"
    finally:
        engine.dispose()


def test_live_redis_and_real_celery_worker_queue_routing_and_ping() -> None:
    """Verify Redis 7 broker, Celery queue routing, and live worker readiness."""
    _require_redis()
    r = redis.Redis.from_url(TEST_REDIS_URL, socket_connect_timeout=2, decode_responses=True)
    try:
        assert r.ping() is True
    finally:
        r.close()

    queues = _configured_worker_queues()
    from app.workers.celery_app import celery_app

    routes = celery_app.conf.task_routes or {}
    for task_name in (
        "app.workers.tasks.ingest_repository_task",
        "app.workers.tasks.parse_repository_task",
        "app.workers.tasks.index_repository_task",
        "app.workers.tasks.build_repository_graph_task",
        "app.workers.tasks.run_change_impact_analysis_task",
    ):
        assert task_name in routes, f"Missing task route for {task_name}"
        assert routes[task_name]["queue"] in queues

    overrides = {
        "REDIS_URL": TEST_REDIS_URL,
        "CELERY_BROKER_URL": os.getenv("CELERY_BROKER_URL", TEST_REDIS_URL),
        "CELERY_RESULT_BACKEND": os.getenv("CELERY_RESULT_BACKEND", TEST_REDIS_URL),
    }
    env = {**os.environ, **overrides}

    with _temporary_env(overrides):
        worker = _spawn_live_celery_worker(env, queues)
        try:
            payload = _wait_for_worker_ready(worker, timeout_seconds=30.0)
            assert payload["status"] == "ok"
        finally:
            _stop_worker(worker)


def test_live_async_celery_pipeline_and_real_failure_recovery(tmp_path: Path) -> None:
    """Run real async ingestion -> parsing -> Stage 4 indexing -> Stage 6 graph & failure recovery.

    Uses `REPOMIND_EMBEDDER_BACKEND=deterministic_test` so the real Celery worker
    generates deterministic 384-dim normalized vectors and persists them into real
    PostgreSQL pgvector without downloading Hugging Face weights during CI.
    """
    _require_postgres()
    _require_redis()
    _clear_test_rate_limits()

    repo_dir = str(tmp_path / "repos")
    bm25_dir = str(tmp_path / "bm25")
    fail_graph_sentinel = tmp_path / "fail_graph.sentinel"
    fail_index_sentinel = tmp_path / "fail_index.sentinel"

    overrides = {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DATABASE_URL,
        "REDIS_URL": TEST_REDIS_URL,
        "CELERY_BROKER_URL": os.getenv("CELERY_BROKER_URL", TEST_REDIS_URL),
        "CELERY_RESULT_BACKEND": os.getenv("CELERY_RESULT_BACKEND", TEST_REDIS_URL),
        "REPO_WORKSPACE_DIR": repo_dir,
        "BM25_INDEX_DIR": bm25_dir,
        "REPOMIND_EMBEDDER_BACKEND": "deterministic_test",
        "REPOMIND_TEST_FAIL_GRAPH_BUILD_SENTINEL": str(fail_graph_sentinel),
        "REPOMIND_TEST_FAIL_INDEXING_SENTINEL": str(fail_index_sentinel),
    }
    env = {**os.environ, **overrides}
    queues = _configured_worker_queues()

    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    created_repo_ids: list[str] = []
    created_user_id: str | None = None
    created_workspace_id: str | None = None

    with _temporary_env(overrides):
        worker = _spawn_live_celery_worker(env, queues)
        try:
            _wait_for_worker_ready(worker, timeout_seconds=30.0)
            from fastapi.testclient import TestClient

            from app.main import app

            client = TestClient(app)
            unique_email = f"live-{uuid.uuid4().hex[:8]}@repomind.dev"
            csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            reg = client.post(
                "/api/v1/auth/register",
                headers={"X-CSRF-Token": csrf},
                json={
                    "full_name": "Live Integration User",
                    "email": unique_email,
                    "password": "StrongPassword!123",
                    "confirm_password": "StrongPassword!123",
                    "terms_accepted": True,
                },
            )
            assert reg.status_code == 201, reg.text
            reg_data = reg.json()
            csrf = reg_data["csrf_token"]
            created_user_id = reg_data["user"]["id"]
            workspace_id = reg_data["workspaces"][0]["id"]
            created_workspace_id = workspace_id

            # --- 1. Stage 2: Upload ZIP (HTTP 202) -> real Celery ingest_repository_task ---
            upload = client.post(
                "/api/v1/repos/upload",
                headers={"X-CSRF-Token": csrf},
                data={"workspace_id": workspace_id, "name": "live-celery-demo"},
                files={"file": ("demo.zip", _make_sample_zip_bytes(), "application/zip")},
            )
            assert upload.status_code == 202, upload.text
            repo_id = upload.json()["repository"]["id"]
            created_repo_ids.append(repo_id)

            detail: dict = {}
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                detail = client.get(f"/api/v1/repos/{repo_id}").json()
                if detail["status"] in ("ready_for_parsing", "ready", "failed"):
                    break
                time.sleep(0.5)
            assert detail["status"] == "ready_for_parsing", detail

            # --- 2. Stage 3: Trigger parsing -> real Celery parse_repository_task ---
            parse_res = client.post(
                f"/api/v1/repos/{repo_id}/parse",
                headers={"X-CSRF-Token": csrf},
            )
            assert parse_res.status_code in (200, 202), parse_res.text
            pstat: dict = {}
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                pstat = client.get(f"/api/v1/repos/{repo_id}/parsing-status").json()
                if pstat["symbol_count"] > 0 and pstat["chunk_count"] > 0:
                    break
                time.sleep(0.5)
            assert pstat["symbol_count"] >= 2, pstat
            assert pstat["chunk_count"] >= 2, pstat

            # --- 3. Stage 4: Trigger indexing -> real Celery index_repository_task ---
            index_res = client.post(
                f"/api/v1/repos/{repo_id}/index",
                headers={"X-CSRF-Token": csrf},
                json={"force_rebuild": True},
            )
            assert index_res.status_code in (200, 202), index_res.text
            istat: dict = {}
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                istat = client.get(f"/api/v1/repos/{repo_id}/indexing-status").json()
                if (
                    istat.get("embedded_chunk_count", 0) >= pstat["chunk_count"]
                    and istat.get("vector_index_version")
                    and istat.get("bm25_index_version")
                ):
                    break
                time.sleep(0.5)
            assert istat["embedded_chunk_count"] >= 2, istat
            saved_vector_ver = istat["vector_index_version"]
            saved_bm25_ver = istat["bm25_index_version"]
            assert saved_vector_ver and saved_bm25_ver, istat

            # Verify actual 384-dim pgvector persistence & <=> cosine similarity in PostgreSQL
            with engine.connect() as conn:
                embedded_rows = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM code_chunks "
                        "WHERE repository_id = :rid AND embedding IS NOT NULL"
                    ),
                    {"rid": repo_id},
                ).scalar()
                assert embedded_rows is not None and embedded_rows >= 2

                dist_row = conn.execute(
                    text(
                        "SELECT embedding <=> embedding AS self_dist "
                        "FROM code_chunks WHERE repository_id = :rid "
                        "AND embedding IS NOT NULL LIMIT 1"
                    ),
                    {"rid": repo_id},
                ).scalar()
                assert dist_row == pytest.approx(0.0, abs=1e-5)

            # Verify vector, bm25, and hybrid retrieval via API against PostgreSQL + bm25s
            for search_mode in ("vector", "bm25", "hybrid"):
                s_res = client.post(
                    f"/api/v1/repos/{repo_id}/search",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "query": "authenticate_user verify_token",
                        "mode": search_mode,
                        "top_k": 5,
                    },
                )
                assert s_res.status_code == 200, f"{search_mode} search failed: {s_res.text}"
                s_data = s_res.json()
                assert len(s_data["results"]) >= 1, f"{search_mode} returned no hits"
                assert any("auth.py" in item["file_path"] for item in s_data["results"])

            # --- 4. Stage 6: Trigger graph build -> real Celery build_repository_graph_task ---
            graph_res = client.post(
                f"/api/v1/repos/{repo_id}/graph/rebuild",
                headers={"X-CSRF-Token": csrf},
                json={"force_rebuild": True},
            )
            assert graph_res.status_code in (200, 202), graph_res.text
            g_overview: dict = {}
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                g_overview = client.get(f"/api/v1/repos/{repo_id}/graph").json()
                if g_overview.get("graph_available"):
                    break
                time.sleep(0.5)
            assert g_overview["graph_available"] is True, g_overview
            assert g_overview["active_version"] is not None, g_overview
            assert g_overview["active_version"]["is_active"] is True
            assert g_overview["statistics"]["total_nodes"] >= 3
            assert g_overview["statistics"]["total_edges"] >= 2
            published_version_id = g_overview["active_version"]["id"]

            # Verify persisted graph version, nodes, and edges in PostgreSQL
            with engine.connect() as conn:
                ver_count = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM graph_index_versions "
                        "WHERE repository_id = :rid AND id = :vid AND is_active = TRUE"
                    ),
                    {"rid": repo_id, "vid": published_version_id},
                ).scalar()
                assert ver_count == 1
                node_count = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM graph_nodes "
                        "WHERE repository_id = :rid AND graph_version_id = :vid"
                    ),
                    {"rid": repo_id, "vid": published_version_id},
                ).scalar()
                edge_count = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM graph_edges "
                        "WHERE repository_id = :rid AND graph_version_id = :vid"
                    ),
                    {"rid": repo_id, "vid": published_version_id},
                ).scalar()
                assert node_count is not None and node_count >= 3
                assert edge_count is not None and edge_count >= 2

            # --- 5. REAL Failure Recovery via Live Celery Worker ---
            # 5a. Real failed Stage 4 reindex -> previous vector & BM25 indexes remain intact!
            fail_index_sentinel.write_text("inject-index-failure", encoding="utf-8")
            try:
                failed_idx_res = client.post(
                    f"/api/v1/repos/{repo_id}/index",
                    headers={"X-CSRF-Token": csrf},
                    json={"force_rebuild": True},
                )
                assert failed_idx_res.status_code in (200, 202), failed_idx_res.text
                failed_idx_job_id = failed_idx_res.json()["id"]

                istat_after: dict = {}
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    istat_after = client.get(f"/api/v1/repos/{repo_id}/indexing-status").json()
                    latest_job = istat_after.get("latest_indexing_job") or {}
                    if (
                        latest_job.get("id") == failed_idx_job_id
                        and latest_job.get("state") in ("FAILED", "COMPLETED", "CANCELLED")
                    ):
                        break
                    time.sleep(0.5)
                assert istat_after["latest_indexing_job"]["id"] == failed_idx_job_id
                assert istat_after["latest_indexing_job"]["state"] == "FAILED", istat_after
                assert istat_after["vector_index_version"] == saved_vector_ver
                assert istat_after["bm25_index_version"] == saved_bm25_ver

                # Confirm search still works with preserved indexes
                s_after = client.post(
                    f"/api/v1/repos/{repo_id}/search",
                    headers={"X-CSRF-Token": csrf},
                    json={"query": "authenticate_user", "mode": "hybrid", "top_k": 5},
                )
                assert s_after.status_code == 200, s_after.text
                assert len(s_after.json()["results"]) >= 1
            finally:
                fail_index_sentinel.unlink(missing_ok=True)

            # 5b. Real failed Stage 6 graph rebuild -> previous active graph remains live!
            fail_graph_sentinel.write_text("inject-graph-failure", encoding="utf-8")
            try:
                failed_graph_res = client.post(
                    f"/api/v1/repos/{repo_id}/graph/rebuild",
                    headers={"X-CSRF-Token": csrf},
                    json={"force_rebuild": True},
                )
                assert failed_graph_res.status_code in (200, 202), failed_graph_res.text
                failed_graph_job_id = failed_graph_res.json()["job"]["id"]

                g_after: dict = {}
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    g_after = client.get(f"/api/v1/repos/{repo_id}/graph").json()
                    latest_gjob = g_after.get("latest_build_job") or {}
                    if (
                        latest_gjob.get("id") == failed_graph_job_id
                        and latest_gjob.get("status") in ("FAILED", "COMPLETED", "CANCELLED")
                    ):
                        break
                    time.sleep(0.5)
                assert g_after["latest_build_job"]["id"] == failed_graph_job_id
                assert g_after["latest_build_job"]["status"] == "FAILED", g_after
                assert g_after["graph_available"] is True
                assert g_after["active_version"]["id"] == published_version_id
                assert g_after["active_version"]["is_active"] is True

                # Confirm nodes and edges of previously published graph are still accessible
                nodes_res = client.get(f"/api/v1/repos/{repo_id}/graph/nodes")
                edges_res = client.get(f"/api/v1/repos/{repo_id}/graph/edges")
                assert nodes_res.status_code == 200 and nodes_res.json()["total"] >= 3
                assert edges_res.status_code == 200 and edges_res.json()["total"] >= 2
            finally:
                fail_graph_sentinel.unlink(missing_ok=True)

            # 5c. Corrupt ZIP ingestion -> failed or rejected + retry verified
            bad_upload = client.post(
                "/api/v1/repos/upload",
                headers={"X-CSRF-Token": csrf},
                data={"workspace_id": workspace_id, "name": "corrupt-zip-repo"},
                files={"file": ("corrupt.zip", b"not-a-valid-zip-payload", "application/zip")},
            )
            if bad_upload.status_code == 202:
                bad_repo_id = bad_upload.json()["repository"]["id"]
                created_repo_ids.append(bad_repo_id)
                bad_job_id = bad_upload.json()["job"]["id"]
                deadline = time.monotonic() + 30.0
                bad_detail: dict = {}
                while time.monotonic() < deadline:
                    bad_detail = client.get(f"/api/v1/repos/{bad_repo_id}").json()
                    if bad_detail["status"] in ("failed", "cancelled"):
                        break
                    time.sleep(0.5)
                assert bad_detail["status"] == "failed", bad_detail

                retry_res = client.post(
                    f"/api/v1/jobs/{bad_job_id}/retry",
                    headers={"X-CSRF-Token": csrf},
                )
                assert retry_res.status_code in (200, 202), retry_res.text
            else:
                assert bad_upload.status_code in (400, 422), bad_upload.text

            # --- 6. Verify API repository deletion cascade on the primary repository ---
            del_res = client.delete(
                f"/api/v1/repos/{repo_id}",
                headers={"X-CSRF-Token": csrf},
            )
            assert del_res.status_code == 200, del_res.text
            created_repo_ids.remove(repo_id)

            with engine.connect() as conn:
                leftover_nodes = conn.execute(
                    text("SELECT COUNT(*) FROM graph_nodes WHERE repository_id = :rid"),
                    {"rid": repo_id},
                ).scalar()
                assert leftover_nodes == 0
        finally:
            fail_graph_sentinel.unlink(missing_ok=True)
            fail_index_sentinel.unlink(missing_ok=True)
            _stop_worker(worker)
            # Always clean up any remaining repositories BEFORE workspace & user cleanup
            # (even when an earlier assertion fails, keeping CI runs reproducible)
            if created_repo_ids or created_workspace_id or created_user_id:
                with engine.begin() as conn:
                    for rid in list(created_repo_ids):
                        conn.execute(
                            text("DELETE FROM repositories WHERE id = :rid"),
                            {"rid": rid},
                        )
                    if created_workspace_id:
                        conn.execute(
                            text("DELETE FROM workspaces WHERE id = :wid"),
                            {"wid": created_workspace_id},
                        )
                    if created_user_id:
                        conn.execute(
                            text("DELETE FROM users WHERE id = :uid"),
                            {"uid": created_user_id},
                        )
            engine.dispose()


def _make_stage7_live_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "app/helper.py",
            (
                "def verify_token(token: str) -> bool:\n"
                "    return token.startswith('rm_')\n\n"
                "def unrelated_math(a: int, b: int) -> int:\n"
                "    return a + b\n"
            ),
        )
        zf.writestr(
            "app/auth.py",
            (
                "from app.helper import verify_token\n\n"
                "def authenticate_user(email: str, token: str) -> bool:\n"
                "    return verify_token(token)\n"
            ),
        )
        zf.writestr(
            "app/routes.py",
            (
                "from fastapi import APIRouter\n"
                "from app.auth import authenticate_user\n\n"
                "router = APIRouter()\n\n"
                '@router.post("/login")\n'
                "def login_handler(email: str, token: str) -> dict:\n"
                "    return {'ok': authenticate_user(email, token)}\n"
            ),
        )
        zf.writestr(
            "tests/test_auth.py",
            (
                "from app.auth import authenticate_user\n\n"
                "def test_authenticate_user() -> None:\n"
                "    assert authenticate_user('ada@example.com', 'rm_1') is True\n"
            ),
        )
        zf.writestr(
            "tests/test_token_unrelated.py",
            (
                "def test_math_only() -> None:\n"
                "    assert 2 + 2 == 4\n"
            ),
        )
    return buf.getvalue()


def test_live_stage7_celery_change_impact_persistence_failure_and_security(
    tmp_path: Path,
) -> None:
    """Execute Stage 7 Change-Impact Analysis via real PostgreSQL 16 + Redis 7 + Celery worker."""
    _require_postgres()
    _require_redis()
    _clear_test_rate_limits()

    fail_impact_sentinel = tmp_path / "fail_impact.sentinel"
    overrides = {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DATABASE_URL,
        "REDIS_URL": TEST_REDIS_URL,
        "CELERY_BROKER_URL": os.getenv("CELERY_BROKER_URL", TEST_REDIS_URL),
        "CELERY_RESULT_BACKEND": os.getenv("CELERY_RESULT_BACKEND", TEST_REDIS_URL),
        "REPO_WORKSPACE_DIR": str(tmp_path / "repos"),
        "BM25_INDEX_DIR": str(tmp_path / "bm25"),
        "REPOMIND_EMBEDDER_BACKEND": "deterministic_test",
        "REPOMIND_TEST_FAIL_IMPACT_SENTINEL": str(fail_impact_sentinel),
    }
    env = {**os.environ, **overrides}
    queues = _configured_worker_queues()

    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    created_repo_ids: list[str] = []
    created_workspace_ids: list[str] = []
    created_user_ids: list[str] = []

    with _temporary_env(overrides):
        worker = _spawn_live_celery_worker(env, queues)
        try:
            _wait_for_worker_ready(worker, timeout_seconds=30.0)
            from fastapi.testclient import TestClient

            from app.main import app

            client = TestClient(app)
            email_owner = f"live-s7-{uuid.uuid4().hex[:8]}@repomind.dev"
            csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            reg = client.post(
                "/api/v1/auth/register",
                headers={"X-CSRF-Token": csrf},
                json={
                    "full_name": "Stage 7 Live Owner",
                    "email": email_owner,
                    "password": "StrongPassword!123",
                    "confirm_password": "StrongPassword!123",
                    "terms_accepted": True,
                },
            )
            assert reg.status_code == 201, reg.text
            csrf = reg.json()["csrf_token"]
            ws_id = reg.json()["workspaces"][0]["id"]
            created_workspace_ids.append(ws_id)
            created_user_ids.append(reg.json()["user"]["id"])

            # 1. Ingest -> Parse -> Build Stage 6 Architecture Graph via live Celery worker
            up = client.post(
                "/api/v1/repos/upload",
                headers={"X-CSRF-Token": csrf},
                data={"workspace_id": ws_id, "name": "live-stage7-impact"},
                files={"file": ("s7.zip", _make_stage7_live_zip_bytes(), "application/zip")},
            )
            assert up.status_code == 202, up.text
            repo_id = up.json()["repository"]["id"]
            created_repo_ids.append(repo_id)

            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                if client.get(f"/api/v1/repos/{repo_id}").json()["status"] == "ready_for_parsing":
                    break
                time.sleep(0.5)

            assert (
                client.post(
                    f"/api/v1/repos/{repo_id}/parse", headers={"X-CSRF-Token": csrf}
                ).status_code
                in (200, 202)
            )
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                if client.get(f"/api/v1/repos/{repo_id}/parsing-status").json()["symbol_count"] > 0:
                    break
                time.sleep(0.5)

            assert (
                client.post(
                    f"/api/v1/repos/{repo_id}/graph/rebuild",
                    headers={"X-CSRF-Token": csrf},
                    json={"force_rebuild": True},
                ).status_code
                in (200, 202)
            )
            deadline = time.monotonic() + 45.0
            g_ov: dict = {}
            while time.monotonic() < deadline:
                g_ov = client.get(f"/api/v1/repos/{repo_id}/graph").json()
                if g_ov.get("graph_available"):
                    break
                time.sleep(0.5)
            assert g_ov["graph_available"] is True, g_ov
            active_graph_ver_id = g_ov["active_version"]["id"]

            # 2. Submit Stage 7 Change-Impact Analysis via FastAPI -> Redis -> live Celery worker
            impact_req = {
                "source_type": "manual_selection",
                "manual_changes": [
                    {
                        "file_path": "app/helper.py",
                        "symbol_name": "verify_token",
                        "change_type": "signature_changed",
                    }
                ],
                "config": {"max_depth": 4, "min_confidence": 0.3, "enable_ai_explanation": False},
                "idempotency_key": f"live-s7-{uuid.uuid4().hex[:8]}",
            }
            c_res = client.post(
                f"/api/v1/repos/{repo_id}/impact-analyses",
                headers={"X-CSRF-Token": csrf},
                json=impact_req,
            )
            assert c_res.status_code == 202, c_res.text
            analysis_id = c_res.json()["id"]

            detail: dict = {}
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                detail = client.get(
                    f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}"
                ).json()
                if detail["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                    break
                time.sleep(0.5)
            assert detail["status"] == "COMPLETED", detail
            assert detail["total_affected_nodes"] >= 2

            items_res = client.get(
                f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/items"
            ).json()
            names = {it["entity_name"] for it in items_res["items"]}
            assert "unrelated_math" not in names, names
            assert any(n in names for n in ("authenticate_user", "login_handler", "auth.py")), names

            tests_res = client.get(
                f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/tests"
            ).json()
            t_paths = {t["test_file_path"] for t in tests_res["items"]}
            assert "tests/test_auth.py" in t_paths, tests_res
            assert "tests/test_token_unrelated.py" not in t_paths, tests_res

            # 3. Real live-worker failed impact analysis preserves prior COMPLETED report & graph
            fail_impact_sentinel.write_text("inject-impact-failure", encoding="utf-8")
            try:
                f_res = client.post(
                    f"/api/v1/repos/{repo_id}/impact-analyses",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "source_type": "manual_selection",
                        "manual_changes": [{"file_path": "app/helper.py"}],
                        "idempotency_key": f"live-fail-{uuid.uuid4().hex[:8]}",
                    },
                )
                assert f_res.status_code == 202, f_res.text
                failed_id = f_res.json()["id"]

                f_detail: dict = {}
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    f_detail = client.get(
                        f"/api/v1/repos/{repo_id}/impact-analyses/{failed_id}"
                    ).json()
                    if f_detail["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                        break
                    time.sleep(0.5)
                assert f_detail["status"] == "FAILED", f_detail
            finally:
                fail_impact_sentinel.unlink(missing_ok=True)

            # Confirm previous completed report & active graph version remain untouched
            prev = client.get(f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}").json()
            assert prev["status"] == "COMPLETED"
            g_after = client.get(f"/api/v1/repos/{repo_id}/graph").json()
            assert g_after["active_version"]["id"] == active_graph_ver_id

            # 4. Cross-workspace isolation (outsider receives 404)
            outsider = TestClient(app)
            o_csrf = outsider.get("/api/v1/auth/csrf").json()["csrf_token"]
            o_reg = outsider.post(
                "/api/v1/auth/register",
                headers={"X-CSRF-Token": o_csrf},
                json={
                    "full_name": "Stage 7 Outsider",
                    "email": f"live-out-{uuid.uuid4().hex[:8]}@repomind.dev",
                    "password": "StrongPassword!123",
                    "confirm_password": "StrongPassword!123",
                    "terms_accepted": True,
                },
            )
            assert o_reg.status_code == 201
            created_workspace_ids.append(o_reg.json()["workspaces"][0]["id"])
            created_user_ids.append(o_reg.json()["user"]["id"])
            assert (
                outsider.get(
                    f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}"
                ).status_code
                == 404
            )

            # 5. Repository deletion cascade-cleans all Stage 7 tables in PostgreSQL 16
            del_res = client.delete(
                f"/api/v1/repos/{repo_id}", headers={"X-CSRF-Token": csrf}
            )
            assert del_res.status_code == 200, del_res.text
            created_repo_ids.remove(repo_id)

            with engine.connect() as conn:
                for tbl in (
                    "change_impact_analyses",
                    "change_impact_items",
                    "change_impact_test_recommendations",
                    "change_impact_api_endpoints",
                ):
                    cnt = conn.execute(
                        text(f"SELECT COUNT(*) FROM {tbl} WHERE repository_id = :rid"),
                        {"rid": repo_id},
                    ).scalar()
                    assert cnt == 0, f"Leftover rows in {tbl} after repo deletion"
        finally:
            fail_impact_sentinel.unlink(missing_ok=True)
            _stop_worker(worker)
            if created_repo_ids or created_workspace_ids or created_user_ids:
                with engine.begin() as conn:
                    for rid in list(created_repo_ids):
                        conn.execute(
                            text("DELETE FROM repositories WHERE id = :rid"), {"rid": rid}
                        )
                    for wid in list(created_workspace_ids):
                        conn.execute(
                            text("DELETE FROM workspaces WHERE id = :wid"), {"wid": wid}
                        )
                    for uid in list(created_user_ids):
                        conn.execute(
                            text("DELETE FROM users WHERE id = :uid"), {"uid": uid}
                        )
            engine.dispose()


def test_live_postgresql_16_concurrent_budget_reservations_and_first_row_race() -> None:
    """Verify atomic PostgreSQL upsert + SELECT FOR UPDATE across separate concurrent sessions."""
    _require_postgres()

    import threading
    from datetime import UTC, datetime

    from sqlalchemy.orm import sessionmaker

    from app.core.config import Settings
    from app.core.exceptions import APIError
    from app.services.llm_budget import get_monthly_budget_status, reserve_llm_budget

    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True, pool_size=8, max_overflow=4)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    # Use a dedicated future UTC month to test the first-ledger-row creation race cleanly.
    test_month_dt = datetime(2099, 7, 15, 12, 0, 0, tzinfo=UTC)
    test_month_key = "2099-07"
    cfg = Settings(
        app_env="test",
        database_url=TEST_DATABASE_URL,
        llm_provider="gemini",
        gemini_model="gemini-3.5-flash-lite",
        llm_monthly_budget_usd=1.00,
    )

    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM llm_budget_reservations WHERE month_key = :mk"),
            {"mk": test_month_key},
        )
        conn.execute(
            text("DELETE FROM llm_monthly_budget_ledgers WHERE month_key = :mk"),
            {"mk": test_month_key},
        )

    num_threads = 6
    barrier = threading.Barrier(num_threads)
    outcomes: list[str] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        with SessionLocal() as db:
            try:
                barrier.wait(timeout=10)
                reserve_llm_budget(
                    db,
                    idempotency_key=f"live_pg_race:{test_month_key}:{idx}:{uuid.uuid4().hex[:8]}",
                    operation_type="chat_run",
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    estimated_max_usd=0.30,
                    settings=cfg,
                    now=test_month_dt,
                )
                with lock:
                    outcomes.append("reserved")
            except APIError as exc:
                assert exc.status_code == 429
                assert exc.code == "LLM_MONTHLY_BUDGET_EXCEEDED"
                with lock:
                    outcomes.append("rejected")
            except Exception as exc:
                with lock:
                    errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(num_threads)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        assert not errors, f"Unexpected concurrent PostgreSQL errors: {errors}"
        # With $1.00 cap and $0.30 per request, strictly 3 succeed ($0.90) and 3 receive 429.
        assert outcomes.count("reserved") == 3, outcomes
        assert outcomes.count("rejected") == 3, outcomes

        with SessionLocal() as db:
            st = get_monthly_budget_status(db, settings=cfg, now=test_month_dt)
            assert st.reserved_spend_usd == pytest.approx(0.90)
            assert st.committed_spend_usd <= 1.00
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM llm_budget_reservations WHERE month_key = :mk"),
                {"mk": test_month_key},
            )
            conn.execute(
                text("DELETE FROM llm_monthly_budget_ledgers WHERE month_key = :mk"),
                {"mk": test_month_key},
            )
        engine.dispose()
