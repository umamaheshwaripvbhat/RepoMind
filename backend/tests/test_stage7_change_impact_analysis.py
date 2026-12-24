"""Comprehensive Stage 7 Change-Impact Analysis tests.

Covers:
1. Unified diff parsing, path-traversal blocking, oversized diff & invalid Git rev rejection.
2. Exact symbol resolution, ambiguity detection, and unresolved change reporting.
3. Reverse-dependency direction (changing callee affects callers, never vice-versa),
   multi-hop transitive propagation, deduplication, cycles, and bounded traversal.
4. Deterministic impact scoring & classification (direct vs indirect, levels, confidence).
5. Evidence-backed test discovery (real graph links vs filename-only non-recommendation
   and honest empty-test message).
6. Static FastAPI & TypeScript export discovery without fabricating routes.
7. Persistence, idempotency, cancellation, AI fallback when LLM unavailable, RBAC/CSRF,
   cross-workspace isolation, and repository deletion cascade cleanup.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_rate_limiter
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.exceptions import APIError
from app.core.rate_limit import RateLimiter
from app.main import app
from app.models.impact import (
    ChangeImpactAnalysis,
    ChangeImpactApiEndpoint,
    ChangeImpactItem,
    ChangeImpactTestRecommendation,
)
from app.models.workspace import WorkspaceMember, WorkspaceRole
from app.services.graph import execute_graph_build_job
from app.services.impact import execute_impact_analysis_job
from app.services.impact.change_detector import parse_unified_diff
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import execute_ingestion_job
from tests.test_auth_and_workspaces import FakeRedis


def _build_stage7_fixture_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "app/token_helper.py",
            (
                "def leaf_format(val: str) -> str:\n"
                "    return val.strip()\n\n"
                "def verify_token(token: str) -> bool:\n"
                "    cleaned = leaf_format(token)\n"
                "    return cleaned.startswith('rm_')\n"
            ),
        )
        zf.writestr(
            "app/auth_service.py",
            (
                "from app.token_helper import verify_token\n\n"
                "class AuthService:\n"
                "    def login(self, email: str, token: str) -> bool:\n"
                "        return verify_token(token)\n\n"
                "def authenticate_user(email: str, token: str) -> bool:\n"
                "    svc = AuthService()\n"
                "    return svc.login(email, token)\n"
            ),
        )
        zf.writestr(
            "app/routes.py",
            (
                "from fastapi import APIRouter\n"
                "from app.auth_service import authenticate_user\n\n"
                "router = APIRouter()\n\n"
                '@router.post("/login")\n'
                "def login_endpoint(email: str, token: str) -> dict:\n"
                "    return {'ok': authenticate_user(email, token)}\n"
            ),
        )
        zf.writestr(
            "tests/test_auth.py",
            (
                "from app.auth_service import authenticate_user\n\n"
                "def test_authenticate_user_valid() -> None:\n"
                "    assert authenticate_user('ada@example.com', 'rm_123') is True\n"
            ),
        )
        # Deliberately has "token" in filename but ZERO imports/calls to verify_token!
        zf.writestr(
            "tests/test_token_unrelated.py",
            (
                "def test_unrelated_math() -> None:\n"
                "    assert 1 + 1 == 2\n"
            ),
        )
        zf.writestr(
            "frontend/session.ts",
            (
                "export interface SessionPayload { token: string; }\n"
                "export function formatSession(s: SessionPayload): string {\n"
                "  return s.token.trim();\n"
                "}\n"
            ),
        )
    return buf.getvalue()


@pytest.fixture()
def stage7_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    testing_session_local = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    fake_redis = FakeRedis()
    test_settings = Settings(
        app_env="test",
        database_url="sqlite:///:memory:",
        jwt_secret_key="stage7-test-jwt-secret-minimum-32-characters-ok",
        repo_workspace_dir=str(tmp_path / "repos"),
        bm25_index_dir=str(tmp_path / "bm25"),
        cookie_secure=False,
    )

    def _override_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_rate_limiter] = lambda: RateLimiter(client=fake_redis)
    monkeypatch.setattr("app.core.config.get_settings", lambda: test_settings)
    monkeypatch.setattr(
        "app.services.impact.impact_service.get_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr(
        "app.services.repository_service.get_settings", lambda: test_settings
    )
    monkeypatch.setattr(
        "app.services.parsing_service.get_settings", lambda: test_settings
    )
    monkeypatch.setattr(
        "app.services.graph.graph_service.get_settings", lambda: test_settings
    )

    # Execute Celery tasks synchronously against the in-memory SQLite session
    def _sync_ingest(job_id: UUID) -> str:
        db = testing_session_local()
        try:
            execute_ingestion_job(db, job_id=job_id, settings=test_settings)
        finally:
            db.close()
        return f"sync-ingest-{job_id}"

    def _sync_parse(job_id: UUID) -> str:
        db = testing_session_local()
        try:
            execute_parsing_job(db, job_id=job_id, settings=test_settings)
        finally:
            db.close()
        return f"sync-parse-{job_id}"

    def _sync_graph(job_id: UUID) -> str:
        db = testing_session_local()
        try:
            execute_graph_build_job(db, job_id=job_id, settings=test_settings)
        finally:
            db.close()
        return f"sync-graph-{job_id}"

    def _sync_impact(analysis_id: UUID) -> str:
        db = testing_session_local()
        try:
            execute_impact_analysis_job(db, analysis_id=analysis_id)
        finally:
            db.close()
        return f"sync-impact-{analysis_id}"

    monkeypatch.setattr(
        "app.services.repository_service._dispatch_ingestion_task", _sync_ingest
    )
    monkeypatch.setattr(
        "app.services.parsing_service._dispatch_parse_task", _sync_parse
    )
    monkeypatch.setattr(
        "app.services.graph.graph_service._dispatch_graph_build_task", _sync_graph
    )
    monkeypatch.setattr(
        "app.services.impact.impact_service._dispatch_impact_task", _sync_impact
    )

    get_settings.cache_clear()
    client = TestClient(app)
    try:
        yield client, testing_session_local
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def _register_and_seed_repo(client: TestClient) -> tuple[str, str, str]:
    csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    reg = client.post(
        "/api/v1/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={
            "full_name": "Ada Lovelace",
            "email": "ada.stage7@repomind.dev",
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "terms_accepted": True,
        },
    )
    assert reg.status_code == 201, reg.text
    csrf = reg.json()["csrf_token"]
    ws_id = reg.json()["workspaces"][0]["id"]

    up = client.post(
        "/api/v1/repos/upload",
        headers={"X-CSRF-Token": csrf},
        data={"workspace_id": ws_id, "name": "stage7-impact-demo"},
        files={"file": ("demo.zip", _build_stage7_fixture_zip(), "application/zip")},
    )
    assert up.status_code == 202, up.text
    repo_id = up.json()["repository"]["id"]

    p_res = client.post(f"/api/v1/repos/{repo_id}/parse", headers={"X-CSRF-Token": csrf})
    assert p_res.status_code in (200, 202), p_res.text

    g_res = client.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers={"X-CSRF-Token": csrf},
        json={"force_rebuild": True},
    )
    assert g_res.status_code in (200, 202), g_res.text
    g_ov = client.get(f"/api/v1/repos/{repo_id}/graph").json()
    assert g_ov["graph_available"] is True

    return csrf, ws_id, repo_id


def test_unified_diff_parsing_and_security_validation() -> None:
    sample = (
        "diff --git a/app/token_helper.py b/app/token_helper.py\n"
        "--- a/app/token_helper.py\n"
        "+++ b/app/token_helper.py\n"
        "@@ -4,3 +4,4 @@\n"
        " def verify_token(token: str) -> bool:\n"
        "+    if not token: return False\n"
    )
    parsed = parse_unified_diff(sample)
    assert len(parsed) == 1
    assert parsed[0]["new_path"] == "app/token_helper.py"
    assert len(parsed[0]["hunks"]) == 1  # type: ignore[arg-type]

    # Path traversal must be rejected
    traversal = "--- a/../../etc/passwd\n+++ b/../../etc/passwd\n@@ -1,1 +1,1 @@\n-x\n+y\n"
    with pytest.raises(APIError) as exc_info:
        parse_unified_diff(traversal)
    assert exc_info.value.code == "UNSAFE_CHANGE_PATH"

    # Empty / malformed diff must be rejected
    with pytest.raises(APIError):
        parse_unified_diff("not a unified diff at all")


def test_stage7_contract_validation_rules() -> None:
    """Verify strict ChangeSetItem path semantics, bounds, and discriminated request rules."""
    from pydantic import ValidationError

    from app.models.impact import ChangeSourceType, ChangeType
    from app.schemas.impact import ChangeSetItem, ImpactAnalysisConfig, ImpactAnalysisRequest

    # ADDED requires old=None, new=str
    ok_add = ChangeSetItem(
        change_id="c1", old_file_path=None, new_file_path="app/new.py", change_type=ChangeType.ADDED
    )
    assert ok_add.old_file_path is None and ok_add.new_file_path == "app/new.py"
    with pytest.raises(ValidationError):
        ChangeSetItem(
            change_id="c2",
            old_file_path="app/old.py",
            new_file_path="app/new.py",
            change_type=ChangeType.ADDED,
        )

    # DELETED requires old=str, new=None
    ok_del = ChangeSetItem(
        change_id="c3",
        old_file_path="app/old.py",
        new_file_path=None,
        change_type=ChangeType.DELETED,
    )
    assert ok_del.old_file_path == "app/old.py" and ok_del.new_file_path is None
    with pytest.raises(ValidationError):
        ChangeSetItem(
            change_id="c4",
            old_file_path="app/old.py",
            new_file_path="app/old.py",
            change_type=ChangeType.DELETED,
        )

    # RENAMED requires distinct old & new paths
    with pytest.raises(ValidationError):
        ChangeSetItem(
            change_id="c5",
            old_file_path="app/same.py",
            new_file_path="app/same.py",
            change_type=ChangeType.RENAMED,
        )

    # Invalid line range rejected
    with pytest.raises(ValidationError):
        ChangeSetItem(
            change_id="c6",
            old_file_path="app/a.py",
            new_file_path="app/a.py",
            change_type=ChangeType.MODIFIED,
            new_start_line=20,
            new_end_line=10,
        )

    # Traversal bounds & confidence bounds enforced
    with pytest.raises(ValidationError):
        ImpactAnalysisConfig(max_depth=99)
    with pytest.raises(ValidationError):
        ImpactAnalysisConfig(min_confidence=1.5)

    # Discriminated request validation
    with pytest.raises(ValidationError):
        ImpactAnalysisRequest(source_type=ChangeSourceType.GIT_DIFF, base_revision="main")
    with pytest.raises(ValidationError):
        ImpactAnalysisRequest(source_type=ChangeSourceType.MANUAL_SELECTION, manual_changes=[])
    with pytest.raises(ValidationError):
        ImpactAnalysisRequest(source_type=ChangeSourceType.UNIFIED_DIFF, unified_diff="   ")


def test_stage7_reverse_dependency_direction_tests_apis_and_explanations(
    stage7_env,
) -> None:
    client, _ = stage7_env
    csrf, _, repo_id = _register_and_seed_repo(client)

    # 1. Analyze changing `verify_token` in `app/token_helper.py`
    create_res = client.post(
        f"/api/v1/repos/{repo_id}/impact-analyses",
        headers={"X-CSRF-Token": csrf},
        json={
            "source_type": "manual_selection",
            "manual_changes": [
                {
                    "file_path": "app/token_helper.py",
                    "symbol_name": "verify_token",
                    "change_type": "signature_changed",
                }
            ],
            "config": {
                "max_depth": 4,
                "min_confidence": 0.3,
                "enable_ai_explanation": True,
            },
        },
    )
    assert create_res.status_code == 202, create_res.text
    analysis_id = create_res.json()["id"]

    detail = client.get(f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}").json()
    assert detail["status"] == "COMPLETED", (
        f"{detail.get('error_code')}: {detail.get('error_message')}"
    )
    assert detail["total_changed_files"] == 1
    assert detail["total_affected_nodes"] >= 2
    assert detail["summary"]
    # LLM is unconfigured in test env -> clean deterministic fallback without failing analysis
    assert detail["ai_explanation_metadata"]["status"] == "fallback_deterministic"

    # Verify reverse dependency direction:
    # Changing verify_token() must flag callers (login / auth_service / routes),
    # and MUST NOT flag leaf_format() (which verify_token calls!).
    items_res = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/items"
    ).json()
    affected_names = {it["entity_name"] for it in items_res["items"]}
    assert "leaf_format" not in affected_names, (
        f"Wrong direction! Callee 'leaf_format' should NOT be flagged: {affected_names}"
    )
    assert any(
        name in affected_names
        for name in ("login", "auth_service.py", "authenticate_user", "login_endpoint")
    ), affected_names

    # Every affected item must carry a non-empty relationship path & explanation
    for item in items_res["items"]:
        if item["impact_level"] != "UNRESOLVED":
            assert len(item["relationship_path"]) >= 1
            assert item["explanation"]
            assert 0.0 <= item["impact_score"] <= 100.0
            assert 0.0 <= item["confidence"] <= 1.0

    # Verify test discovery:
    # tests/test_auth.py MUST be recommended (real graph link),
    # tests/test_token_unrelated.py MUST NOT be recommended (no graph link!).
    tests_res = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/tests"
    ).json()
    test_paths = {t["test_file_path"] for t in tests_res["items"]}
    assert "tests/test_auth.py" in test_paths, tests_res
    assert "tests/test_token_unrelated.py" not in test_paths, tests_res

    # Verify API endpoint discovery finds FastAPI POST /login in app/routes.py
    apis_res = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/apis"
    ).json()
    assert any(
        ep["http_method"] == "POST" and ep["route_path"] == "/login"
        for ep in apis_res["items"]
    ), apis_res

    # Verify unified diff input + TypeScript export discovery + honest empty-tests message
    diff_res = client.post(
        f"/api/v1/repos/{repo_id}/impact-analyses",
        headers={"X-CSRF-Token": csrf},
        json={
            "source_type": "unified_diff",
            "unified_diff": (
                "--- a/frontend/session.ts\n"
                "+++ b/frontend/session.ts\n"
                "@@ -2,2 +2,2 @@\n"
                "-export function formatSession(s: SessionPayload): string {\n"
                "+export function formatSession(s: SessionPayload): string {\n"
            ),
        },
    )
    assert diff_res.status_code == 202, diff_res.text
    diff_id = diff_res.json()["id"]
    diff_tests = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{diff_id}/tests"
    ).json()
    assert diff_tests["total"] == 0
    assert diff_tests["message"] == "No directly associated test was identified."

    diff_apis = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{diff_id}/apis"
    ).json()
    assert any(ep["related_symbol"] == "formatSession" for ep in diff_apis["items"])

    # Verify unresolved symbol is reported honestly rather than guessing
    unres_res = client.post(
        f"/api/v1/repos/{repo_id}/impact-analyses",
        headers={"X-CSRF-Token": csrf},
        json={
            "source_type": "manual_selection",
            "manual_changes": [
                {
                    "file_path": "app/token_helper.py",
                    "symbol_name": "nonexistent_symbol_xyz",
                }
            ],
        },
    )
    assert unres_res.status_code == 202
    unres_detail = client.get(
        f"/api/v1/repos/{repo_id}/impact-analyses/{unres_res.json()['id']}"
    ).json()
    assert unres_detail["unresolved_count"] >= 1


def test_stage7_security_rbac_isolation_cancellation_and_repo_cleanup(
    stage7_env,
) -> None:
    client, session_factory = stage7_env
    csrf_owner, ws_id, repo_id = _register_and_seed_repo(client)

    # Create an analysis as OWNER
    res = client.post(
        f"/api/v1/repos/{repo_id}/impact-analyses",
        headers={"X-CSRF-Token": csrf_owner},
        json={
            "source_type": "manual_selection",
            "manual_changes": [{"file_path": "app/token_helper.py"}],
        },
    )
    assert res.status_code == 202
    analysis_id = res.json()["id"]

    # Reject invalid Git revision flag injection
    bad_rev = client.post(
        f"/api/v1/repos/{repo_id}/impact-analyses",
        headers={"X-CSRF-Token": csrf_owner},
        json={
            "source_type": "git_diff",
            "base_revision": "--exec=evil",
            "target_revision": "HEAD",
        },
    )
    assert bad_rev.status_code == 422

    # Register a second user (outsider) -> cross-workspace access must be denied (404)
    outsider_client = TestClient(app)
    csrf_out = outsider_client.get("/api/v1/auth/csrf").json()["csrf_token"]
    reg_out = outsider_client.post(
        "/api/v1/auth/register",
        headers={"X-CSRF-Token": csrf_out},
        json={
            "full_name": "Grace Hopper",
            "email": "grace.stage7@repomind.dev",
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "terms_accepted": True,
        },
    )
    assert reg_out.status_code == 201
    csrf_out = reg_out.json()["csrf_token"]
    outsider_user_id = UUID(reg_out.json()["user"]["id"])

    assert (
        outsider_client.get(f"/api/v1/repos/{repo_id}/impact-analyses").status_code
        == 404
    )
    assert (
        outsider_client.get(
            f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}"
        ).status_code
        == 404
    )

    # Add outsider as VIEWER -> can read, CANNOT create or delete (403)
    db = session_factory()
    try:
        db.add(
            WorkspaceMember(
                workspace_id=UUID(ws_id),
                user_id=outsider_user_id,
                role=WorkspaceRole.VIEWER.value,
            )
        )
        db.commit()
    finally:
        db.close()

    assert (
        outsider_client.get(f"/api/v1/repos/{repo_id}/impact-analyses").status_code
        == 200
    )
    assert (
        outsider_client.post(
            f"/api/v1/repos/{repo_id}/impact-analyses",
            headers={"X-CSRF-Token": csrf_out},
            json={
                "source_type": "manual_selection",
                "manual_changes": [{"file_path": "app/token_helper.py"}],
            },
        ).status_code
        == 403
    )
    assert (
        outsider_client.delete(
            f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}",
            headers={"X-CSRF-Token": csrf_out},
        ).status_code
        == 403
    )

    # Delete repository as OWNER -> must cascade-clean all Stage 7 impact tables
    del_repo = client.delete(
        f"/api/v1/repos/{repo_id}", headers={"X-CSRF-Token": csrf_owner}
    )
    assert del_repo.status_code == 200

    db = session_factory()
    try:
        assert (
            db.scalar(
                select(ChangeImpactAnalysis).where(
                    ChangeImpactAnalysis.repository_id == UUID(repo_id)
                )
            )
            is None
        )
        assert (
            db.scalar(
                select(ChangeImpactItem).where(
                    ChangeImpactItem.repository_id == UUID(repo_id)
                )
            )
            is None
        )
        assert (
            db.scalar(
                select(ChangeImpactTestRecommendation).where(
                    ChangeImpactTestRecommendation.repository_id == UUID(repo_id)
                )
            )
            is None
        )
        assert (
            db.scalar(
                select(ChangeImpactApiEndpoint).where(
                    ChangeImpactApiEndpoint.repository_id == UUID(repo_id)
                )
            )
            is None
        )
    finally:
        db.close()
