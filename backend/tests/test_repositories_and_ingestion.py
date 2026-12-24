"""Stage 2 tests: GitHub/ZIP ingestion, Zip-Slip/bomb, secrets, RBAC, jobs, cleanup."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import zipfile
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_rate_limiter
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.exceptions import APIError
from app.core.rate_limit import RateLimiter
from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.main import app
from app.models import (
    IndexingJob,
    JobState,
    Repository,
    RepositoryFile,
    RepositoryStatus,
    SecretScanFinding,
)
from app.services.github_service import ValidatedGitHubRepo, validate_github_url, verify_public_dns
from app.services.repository_service import TransientIngestionError, execute_ingestion_job
from app.services.zip_service import extract_zip_safely


class FakeRedis:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def incr(self, name: str) -> int:
        self._counts[name] = self._counts.get(name, 0) + 1
        return self._counts[name]

    def expire(self, name: str, time: int) -> bool:
        return True

    def ttl(self, name: str) -> int:
        return 60


def _make_zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.fixture()
def stage2_env(tmp_path: Path) -> Generator[tuple[Session, Path, Settings], None, None]:
    workspace_dir = tmp_path / "repo_workspaces"
    workspace_dir.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    test_settings = Settings(
        app_env="test",
        repo_workspace_dir=str(workspace_dir),
        max_zip_upload_bytes=2 * 1024 * 1024,
        max_extracted_bytes=4 * 1024 * 1024,
        max_single_file_bytes=512 * 1024,
        max_files_per_repo=200,
        max_zip_compression_ratio=20.0,
    )

    fake_redis = FakeRedis()
    limiter = RateLimiter(client=fake_redis)

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_rate_limiter] = lambda: limiter

    db = TestingSessionLocal()
    try:
        with (
            patch("app.core.config.get_settings", return_value=test_settings),
            patch("app.services.repository_service.get_settings", return_value=test_settings),
            patch("app.services.zip_service.get_settings", return_value=test_settings),
            patch("app.services.github_service.get_settings", return_value=test_settings),
            patch("app.core.secret_scanner.get_settings", return_value=test_settings),
            patch(
                "app.services.repository_service._dispatch_ingestion_task",
                return_value="task-1",
            ),
            patch("app.services.repository_service._dispatch_cleanup_task", return_value=None),
            patch("app.services.repository_service.publish_job_event", return_value="1-0"),
            patch("app.services.repository_service.request_job_cancel", return_value=None),
            patch("app.services.repository_service.is_job_cancelled_in_redis", return_value=False),
            patch("app.services.repository_service.clear_job_cancel", return_value=None),
        ):
            yield db, workspace_dir, test_settings
    finally:
        db.close()
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(CSRF_COOKIE_NAME)
    if not token:
        res = client.get("/api/v1/auth/csrf")
        token = res.json()["csrf_token"]
    return {CSRF_HEADER_NAME: token}


def _register_user(
    client: TestClient, *, email: str, full_name: str = "Repo Owner"
) -> tuple[dict, str]:
    res = client.post(
        "/api/v1/auth/register",
        headers=_csrf_headers(client),
        json={
            "full_name": full_name,
            "email": email,
            "password": "RepoMind!Strong99",
            "confirm_password": "RepoMind!Strong99",
            "terms_accepted": True,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return body, body["workspaces"][0]["id"]


def test_github_url_validation_and_ssrf_blocking() -> None:
    owner, repo, canonical = validate_github_url("https://github.com/fastapi/fastapi.git")
    assert owner == "fastapi"
    assert repo == "fastapi"
    assert canonical == "https://github.com/fastapi/fastapi"

    bad_urls = [
        "http://github.com/fastapi/fastapi",
        "https://gitlab.com/fastapi/fastapi",
        "file:///etc/passwd",
        "ssh://git@github.com/fastapi/fastapi.git",
        "https://user:secret@github.com/fastapi/fastapi",
        "https://github.com/fastapi/fastapi?foo=bar",
        "https://github.com/only-owner",
        "https://169.254.169.254/latest/meta-data",
    ]
    for url in bad_urls:
        with pytest.raises(APIError):
            validate_github_url(url)

    # SSRF guard blocks loopback IP resolution
    with patch(
        "app.services.github_service.socket.getaddrinfo",
        return_value=[(2, 1, 6, "", ("127.0.0.1", 443))],
    ):
        with pytest.raises(APIError) as exc_info:
            verify_public_dns("github.com")
        assert exc_info.value.code == "SSRF_BLOCKED"


def test_zip_slip_symlink_and_zip_bomb_protection(
    stage2_env: tuple[Session, Path, Settings], tmp_path: Path
) -> None:
    _, _, settings = stage2_env

    # 1. Zip-Slip path traversal
    slip_zip = tmp_path / "slip.zip"
    slip_zip.write_bytes(_make_zip_bytes({"../../evil.txt": "pwned"}))
    with pytest.raises(ValueError, match="traversal"):
        extract_zip_safely(zip_path=slip_zip, extract_dir=tmp_path / "out_slip", settings=settings)

    # 2. Absolute path entry
    abs_zip = tmp_path / "abs.zip"
    abs_zip.write_bytes(_make_zip_bytes({"/etc/passwd": "root:x:0:0"}))
    with pytest.raises(ValueError, match="absolute path"):
        extract_zip_safely(zip_path=abs_zip, extract_dir=tmp_path / "out_abs", settings=settings)

    # 3. Symlink inside ZIP
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("link.py")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/hosts")
    with pytest.raises(ValueError, match="Symlink"):
        extract_zip_safely(zip_path=sym_zip, extract_dir=tmp_path / "out_sym", settings=settings)

    # 4. ZIP bomb (huge zeros compressing > 20x ratio)
    bomb_zip = tmp_path / "bomb.zip"
    bomb_zip.write_bytes(_make_zip_bytes({"huge.txt": b"0" * (1024 * 1024)}))
    with pytest.raises(ValueError, match="ZIP bomb|compression ratio"):
        extract_zip_safely(zip_path=bomb_zip, extract_dir=tmp_path / "out_bomb", settings=settings)


def test_zip_upload_secret_detection_redaction_false_positive_and_cleanup(
    stage2_env: tuple[Session, Path, Settings],
) -> None:
    db, workspace_dir, settings = stage2_env
    client = TestClient(app)
    _, ws_id = _register_user(client, email="scanner@example.com")

    # Reject non-ZIP file
    bad_upload = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Bad Upload"},
        files={"file": ("not_a_zip.txt", b"hello world", "text/plain")},
    )
    assert bad_upload.status_code == 422

    # Reject oversized ZIP (> 2 MB configured in fixture)
    big_bytes = b"PK\x03\x04" + b"A" * (2 * 1024 * 1024 + 100)
    oversized = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Too Big"},
        files={"file": ("big.zip", big_bytes, "application/zip")},
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "ZIP_FILE_TOO_LARGE"

    # Build valid ZIP containing source code, a .env file, and embedded secrets
    aws_secret = "AKIAIOSFODNN7EXAMPLE"
    gh_secret = "ghp_1234567890abcdef1234567890abcdef1234"
    db_secret = "SuperSecretDbPass99"
    zip_payload = _make_zip_bytes(
        {
            "sample-app/app.py": (
                f'AWS_KEY = "{aws_secret}"\n'
                f'GH_TOKEN = "{gh_secret}"\n'
                f'DB_URL = "postgresql://admin:{db_secret}@db.internal:5432/prod"\n'
                "def greet():\n    return 'hello'\n"
            ),
            "sample-app/ui.ts": "export const version = '1.0.0';\n",
            "sample-app/.env": "PROD_SECRET=topsecretvalue123456\n",
        }
    )

    upload_res = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Sample App"},
        files={"file": ("sample-app.zip", zip_payload, "application/zip")},
    )
    assert upload_res.status_code == 202, upload_res.text
    created = upload_res.json()
    repo_id = created["repository"]["id"]
    job_id = created["job"]["id"]
    assert "celery_task_id" not in created["job"]

    # Duplicate ZIP upload in same workspace is rejected
    dup_res = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Duplicate App"},
        files={"file": ("sample-app.zip", zip_payload, "application/zip")},
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "DUPLICATE_REPOSITORY"

    # Execute background ingestion job
    completed_job = execute_ingestion_job(db, job_id=UUID(job_id), settings=settings)
    assert completed_job.state == JobState.COMPLETED.value
    assert completed_job.progress_pct == 100

    # Verify sanitized file has ALL secrets redacted and .env excluded
    sanitized_app = (workspace_dir / repo_id / "sanitized" / "app.py").read_text(encoding="utf-8")
    assert aws_secret not in sanitized_app
    assert gh_secret not in sanitized_app
    assert db_secret not in sanitized_app
    assert "[REDACTED_SECRET]" in sanitized_app
    assert not (workspace_dir / repo_id / "sanitized" / ".env").exists()

    # Verify raw uploaded zip cleaned up automatically
    assert not (workspace_dir / repo_id / "uploads").exists()

    # Verify repository detail, file inventory, and findings (NEVER contain plaintext secrets!)
    detail = client.get(f"/api/v1/repos/{repo_id}").json()
    assert detail["status"] == RepositoryStatus.READY_FOR_PARSING.value
    assert detail["file_count"] == 2
    assert detail["language_stats"]["python"] == 1
    assert detail["language_stats"]["typescript"] == 1
    assert detail["active_findings_count"] >= 4

    files = client.get(f"/api/v1/repos/{repo_id}/files").json()
    env_entry = next(f for f in files if f["file_path"] == ".env")
    assert env_entry["is_excluded"] is True

    findings_res = client.get(f"/api/v1/repos/{repo_id}/findings")
    assert findings_res.status_code == 200
    assert aws_secret not in findings_res.text
    assert gh_secret not in findings_res.text
    assert db_secret not in findings_res.text
    assert "topsecretvalue123456" not in findings_res.text

    findings = findings_res.json()
    valid_severities = {"critical", "high", "medium", "low", "info"}
    valid_actions = {"excluded", "redacted", "ignored", "review_required"}
    for item in findings:
        assert item["severity"] in valid_severities
        assert item["action_taken"] in valid_actions
        assert len(item["secret_fingerprint"]) == 64
        # Ensure preview is not a raw source-code line fragment
        assert "AWS_KEY" not in item["redacted_preview"]
        assert "DB_URL" not in item["redacted_preview"]

    aws_finding = next(f for f in findings if f["rule_id"] == "aws-access-key-id")
    unkeyed_sha256 = hashlib.sha256(
        f"{aws_finding['file_path']}:aws-access-key-id:{aws_secret}".encode()
    ).hexdigest()
    assert aws_finding["secret_fingerprint"] != unkeyed_sha256

    first_finding = findings[0]
    assert first_finding["remediation"]

    # Mark finding as false positive -> action becomes "ignored"
    fp_res = client.patch(
        f"/api/v1/repos/{repo_id}/findings/{first_finding['id']}",
        headers=_csrf_headers(client),
        json={"is_false_positive": True, "false_positive_reason": "Test fixture key"},
    )
    assert fp_res.status_code == 200
    assert fp_res.json()["is_false_positive"] is True
    assert fp_res.json()["action_taken"] == "ignored"
    assert fp_res.json()["reviewed_at"].endswith("Z")

    # Verify SSE job events endpoint returns event_id & sequence cleanly
    sse = client.get(f"/api/v1/jobs/{job_id}/events")
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers["content-type"]
    data_lines = [
        line[len("data: ") :]
        for line in sse.text.splitlines()
        if line.startswith("data: ")
    ]
    status_payload = json.loads(data_lines[0])
    assert status_payload["event_id"]
    assert isinstance(status_payload["sequence"], int)
    assert status_payload["state"] == "COMPLETED"

    # Delete repository and confirm both DB records and workspace disk directory are wiped
    assert (workspace_dir / repo_id).exists()
    del_res = client.delete(f"/api/v1/repos/{repo_id}", headers=_csrf_headers(client))
    assert del_res.status_code == 200
    assert not (workspace_dir / repo_id).exists()
    assert db.get(Repository, UUID(repo_id)) is None
    assert (
        db.scalar(
            select(RepositoryFile.id).where(RepositoryFile.repository_id == UUID(repo_id))
        )
        is None
    )
    assert (
        db.scalar(
            select(SecretScanFinding.id).where(SecretScanFinding.repository_id == UUID(repo_id))
        )
        is None
    )


def test_github_connection_duplicate_retry_cancel_and_transient_recovery(
    stage2_env: tuple[Session, Path, Settings],
) -> None:
    db, workspace_dir, settings = stage2_env
    client = TestClient(app)
    _, ws_id = _register_user(client, email="github-user@example.com")

    validated_repo = ValidatedGitHubRepo(
        owner="octocat",
        repo="hello-world",
        canonical_url="https://github.com/octocat/hello-world",
        branch="main",
        default_branch="main",
        size_kb=120,
        is_private=False,
    )

    with patch(
        "app.services.repository_service.validate_github_repository_access",
        return_value=(validated_repo, False),
    ):
        res = client.post(
            "/api/v1/repos/github",
            headers=_csrf_headers(client),
            json={
                "workspace_id": ws_id,
                "url": "https://github.com/octocat/hello-world",
            },
        )
        assert res.status_code == 202, res.text
        repo_id = res.json()["repository"]["id"]
        job_id = res.json()["job"]["id"]

        # Duplicate GitHub repo+branch in same workspace rejected
        dup = client.post(
            "/api/v1/repos/github",
            headers=_csrf_headers(client),
            json={
                "workspace_id": ws_id,
                "url": "https://github.com/octocat/hello-world",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "DUPLICATE_REPOSITORY"

    # 1. Cancel queued job
    cancel_res = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=_csrf_headers(client))
    assert cancel_res.status_code == 200
    assert cancel_res.json()["state"] == JobState.CANCELLED.value
    assert cancel_res.json()["cancelled_at"].endswith("Z")

    # 2. Retry cancelled job -> simulates transient timeout first
    retry_res = client.post(f"/api/v1/jobs/{job_id}/retry", headers=_csrf_headers(client))
    assert retry_res.status_code == 202
    retry_job_id = retry_res.json()["id"]
    assert retry_res.json()["retry_count"] == 1

    def _timeout_clone(**_kwargs) -> str:
        raise TimeoutError("Simulated transient GitHub timeout")

    with pytest.raises(TransientIngestionError):
        execute_ingestion_job(
            db,
            job_id=UUID(retry_job_id),
            clone_fn=_timeout_clone,
            settings=settings,
        )

    # 3. Recovery run succeeds when clone works
    def _fake_clone(*, target_dir: Path, **_kwargs) -> str:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "main.py").write_text("print('hello repomind')\n", encoding="utf-8")
        return "abc123def456"

    # Reset job back to QUEUED as Celery retry does, then execute cleanly
    retry_job = db.get(IndexingJob, UUID(retry_job_id))
    assert retry_job is not None
    retry_job.state = JobState.QUEUED.value
    db.commit()

    finished = execute_ingestion_job(
        db,
        job_id=UUID(retry_job_id),
        clone_fn=_fake_clone,
        settings=settings,
    )
    assert finished.state == JobState.COMPLETED.value
    assert (workspace_dir / repo_id / "sanitized" / "main.py").exists()

    # Idempotency: calling execute again on terminal job is a safe no-op
    again = execute_ingestion_job(
        db,
        job_id=UUID(retry_job_id),
        clone_fn=_timeout_clone,
        settings=settings,
    )
    assert again.state == JobState.COMPLETED.value


def test_repository_workspace_rbac_and_cross_workspace_isolation(
    stage2_env: tuple[Session, Path, Settings],
) -> None:
    owner_client = TestClient(app)
    viewer_client = TestClient(app)
    member_client = TestClient(app)
    outsider_client = TestClient(app)

    _, ws_id = _register_user(owner_client, email="repo-owner@example.com", full_name="Owner")
    _register_user(viewer_client, email="repo-viewer@example.com", full_name="Viewer")
    _register_user(member_client, email="repo-member@example.com", full_name="Member")
    _register_user(outsider_client, email="repo-outsider@example.com", full_name="Outsider")

    # Owner creates a team workspace and invites Viewer + Member
    team_ws_id = owner_client.post(
        "/api/v1/workspaces",
        headers=_csrf_headers(owner_client),
        json={"name": "Engineering"},
    ).json()["id"]

    member_roles = [
        ("repo-viewer@example.com", "viewer"),
        ("repo-member@example.com", "member"),
    ]
    for email, role in member_roles:
        assert (
            owner_client.post(
                f"/api/v1/workspaces/{team_ws_id}/members",
                headers=_csrf_headers(owner_client),
                json={"email": email, "role": role},
            ).status_code
            == 201
        )

    zip_bytes = _make_zip_bytes({"hello.py": "x = 1\n"})

    # VIEWER cannot upload a repository (403)
    viewer_upload = viewer_client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(viewer_client),
        data={"workspace_id": team_ws_id, "name": "Forbidden"},
        files={"file": ("hello.zip", zip_bytes, "application/zip")},
    )
    assert viewer_upload.status_code == 403

    # MEMBER can upload a repository (202)
    member_upload = member_client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(member_client),
        data={"workspace_id": team_ws_id, "name": "Member Repo"},
        files={"file": ("hello.zip", zip_bytes, "application/zip")},
    )
    assert member_upload.status_code == 202
    repo_id = member_upload.json()["repository"]["id"]

    # VIEWER can read repository, Outsider gets 404 (no enumeration)
    assert viewer_client.get(f"/api/v1/repos/{repo_id}").status_code == 200
    assert outsider_client.get(f"/api/v1/repos/{repo_id}").status_code == 404
    assert outsider_client.get(f"/api/v1/repos?workspace_id={team_ws_id}").status_code == 404

    # MEMBER cannot rename (requires ADMIN+) or delete (requires OWNER)
    assert (
        member_client.patch(
            f"/api/v1/repos/{repo_id}",
            headers=_csrf_headers(member_client),
            json={"name": "Renamed By Member"},
        ).status_code
        == 403
    )
    assert (
        member_client.delete(
            f"/api/v1/repos/{repo_id}",
            headers=_csrf_headers(member_client),
        ).status_code
        == 403
    )

    # OWNER can rename and delete
    assert (
        owner_client.patch(
            f"/api/v1/repos/{repo_id}",
            headers=_csrf_headers(owner_client),
            json={"name": "Owner Renamed"},
        ).status_code
        == 200
    )
    assert (
        owner_client.delete(
            f"/api/v1/repos/{repo_id}",
            headers=_csrf_headers(owner_client),
        ).status_code
        == 200
    )
    assert ws_id != team_ws_id


def test_celery_ingestion_task_retries_and_exhaustion(
    stage2_env: tuple[Session, Path, Settings],
) -> None:
    """Verify Celery task wrapper increments retry_count and fails cleanly when exhausted."""
    from app.workers.tasks import ingest_repository_task

    db, _, _ = stage2_env
    client = TestClient(app)
    _, ws_id = _register_user(client, email="celery-retry@example.com")

    zip_bytes = _make_zip_bytes({"retry_test.py": "print('retry')\n"})
    res = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Retry Test"},
        files={"file": ("retry.zip", zip_bytes, "application/zip")},
    )
    assert res.status_code == 202
    job_id = res.json()["job"]["id"]

    job = db.get(IndexingJob, UUID(job_id))
    assert job is not None
    job.max_retries = 0  # Force exhaustion path cleanly on transient failure
    db.commit()

    class _SessionProxy:
        def __init__(self, inner: Session) -> None:
            self._inner = inner

        def __getattr__(self, item: str):
            return getattr(self._inner, item)

        def close(self) -> None:
            pass

    with (
        patch("app.workers.tasks.SessionLocal", return_value=_SessionProxy(db)),
        patch(
            "app.workers.tasks.execute_ingestion_job",
            side_effect=TransientIngestionError("Network dropped"),
        ),
        patch("app.workers.tasks.publish_job_event", return_value="1-0"),
    ):
        result = ingest_repository_task.run(job_id)

    assert result["state"] == JobState.FAILED.value
    refreshed = db.get(IndexingJob, UUID(job_id))
    assert refreshed is not None
    assert refreshed.error_code == "TRANSIENT_RETRIES_EXHAUSTED"
    assert refreshed.completed_at is not None


def test_error_sanitization_never_leaks_secrets_or_internal_paths() -> None:
    from app.services.repository_service import _sanitize_public_error

    leaked = RuntimeError(
        "fatal: failed https://x-access-token:ghp_1234567890abcdef1234567890abcdef1234@github.com/a/b"
    )
    safe = _sanitize_public_error(leaked)
    assert "ghp_1234567890abcdef1234567890abcdef1234" not in safe
    assert "x-access-token" not in safe

    path_err = RuntimeError("Permission denied: /data/repos/1234/sanitized/app.py")
    safe_path = _sanitize_public_error(path_err)
    assert "/data/repos/" not in safe_path
