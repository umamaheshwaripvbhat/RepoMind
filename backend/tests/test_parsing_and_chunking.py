"""Stage 3 tests: Tree-sitter AST parsing (Py/JS/TS), chunking, explorer APIs, RBAC, retries."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_rate_limiter
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.rate_limit import RateLimiter
from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.main import app
from app.models import (
    CodeChunk,
    CodeSymbol,
    IndexingJob,
    JobState,
    RepositoryStatus,
)
from app.rag.chunker import generate_code_chunks
from app.rag.parser import parse_source_file
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import TransientIngestionError, execute_ingestion_job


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


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path_str, content in files.items():
            zf.writestr(path_str, content)
    return buf.getvalue()


@pytest.fixture()
def stage3_env(tmp_path: Path) -> Generator[tuple[Session, Path, Settings], None, None]:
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
            patch("app.services.parsing_service.get_settings", return_value=test_settings),
            patch("app.services.zip_service.get_settings", return_value=test_settings),
            patch("app.core.secret_scanner.get_settings", return_value=test_settings),
            patch(
                "app.services.repository_service._dispatch_ingestion_task",
                return_value="ingest-task-1",
            ),
            patch(
                "app.services.parsing_service._dispatch_parse_task",
                return_value="parse-task-1",
            ),
            patch("app.services.repository_service._dispatch_cleanup_task", return_value=None),
            patch("app.services.repository_service.publish_job_event", return_value="1-0"),
            patch("app.services.parsing_service.publish_job_event", return_value="2-0"),
            patch("app.services.repository_service.is_job_cancelled_in_redis", return_value=False),
            patch("app.services.parsing_service.is_job_cancelled_in_redis", return_value=False),
            patch("app.services.repository_service.clear_job_cancel", return_value=None),
            patch("app.services.parsing_service.clear_job_cancel", return_value=None),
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
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    return {CSRF_HEADER_NAME: token}


def _register_user(client: TestClient, *, email: str, full_name: str = "AST Dev") -> str:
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
    return res.json()["workspaces"][0]["id"]


# --- Pure Unit Tests: Tree-sitter Parser & AST-Aware Chunker ---


def test_python_ast_parsing_classes_methods_nested_functions_imports_and_lines() -> None:
    source = (
        "import os\n"
        "from app.core.security import verify_password\n\n"
        "class BaseService:\n"
        "    pass\n\n"
        "class AuthService(BaseService):\n"
        '    """Handles user authentication."""\n'
        "    def login(self, email: str, password: str) -> bool:\n"
        "        def normalize(val: str) -> str:\n"
        "            return val.strip().lower()\n"
        "        return verify_password(password, normalize(email))\n"
    )
    parsed = parse_source_file(
        file_path="src/auth_service.py", source_text=source, language="python"
    )
    assert parsed.parser_type == "tree_sitter"
    assert parsed.parse_status == "parsed"
    assert len(parsed.syntax_errors) == 0

    by_qual = {s.qualified_name: s for s in parsed.symbols}
    assert "BaseService" in by_qual
    assert "AuthService" in by_qual
    assert "AuthService.login" in by_qual
    assert "AuthService.login.normalize" in by_qual

    login_sym = by_qual["AuthService.login"]
    assert login_sym.symbol_type == "method"
    assert login_sym.parent_local_id == by_qual["AuthService"].local_id
    assert login_sym.start_line == 9
    assert login_sym.end_line == 12
    assert "email: str" in login_sym.parameters

    nested_sym = by_qual["AuthService.login.normalize"]
    assert nested_sym.symbol_type == "function"
    assert nested_sym.parent_local_id == login_sym.local_id
    assert nested_sym.start_line == 10
    assert nested_sym.end_line == 11
    # Verify 1-based inclusive column coordinates (4-space indented method starts at col 5)
    assert login_sym.start_column == 5
    assert nested_sym.start_column == 9
    assert nested_sym.end_column >= 1

    # Imports and inheritance relationships
    modules = {imp.source_module for imp in parsed.imports}
    assert "os" in modules
    assert "app.core.security" in modules
    assert any(
        r.relationship_type == "inherits" and r.target_name == "BaseService"
        for r in parsed.relationships
    )


def test_javascript_and_typescript_ast_parsing() -> None:
    js_src = (
        "const fs = require('node:fs');\n"
        "import { helper } from './utils';\n\n"
        "export class BaseClient {}\n"
        "export class ApiClient extends BaseClient {\n"
        "  fetchData(id) {\n"
        "    function buildUrl(x) { return `/items/${x}`; }\n"
        "    return helper(buildUrl(id));\n"
        "  }\n"
        "}\n"
        "export const formatItem = (item) => String(item);\n"
    )
    js_parsed = parse_source_file(
        file_path="src/client.js", source_text=js_src, language="javascript"
    )
    assert js_parsed.parse_status == "parsed"
    js_names = {s.qualified_name: s for s in js_parsed.symbols}
    assert "ApiClient" in js_names
    assert "ApiClient.fetchData" in js_names
    assert "ApiClient.fetchData.buildUrl" in js_names
    assert "formatItem" in js_names
    assert js_names["formatItem"].is_exported is True
    assert {imp.source_module for imp in js_parsed.imports} == {"node:fs", "./utils"}
    assert any(
        r.relationship_type == "inherits" and r.target_name == "BaseClient"
        for r in js_parsed.relationships
    )

    ts_src = (
        "import type { User } from './types';\n"
        "export interface Identifiable { id: string; }\n"
        "export type UserId = string;\n"
        "export enum Role { Owner = 'owner', Viewer = 'viewer' }\n"
        "export class UserRepo implements Identifiable {\n"
        "  id: string = '1';\n"
        "  async getUser(userId: UserId): Promise<User | null> {\n"
        "    return null;\n"
        "  }\n"
        "}\n"
    )
    ts_parsed = parse_source_file(
        file_path="src/user_repo.ts", source_text=ts_src, language="typescript"
    )
    assert ts_parsed.parse_status == "parsed"
    ts_types = {s.symbol_name: s.symbol_type for s in ts_parsed.symbols}
    assert ts_types["Identifiable"] == "interface"
    assert ts_types["UserId"] == "type"
    assert ts_types["Role"] == "enum"
    assert ts_types["UserRepo"] == "class"
    assert ts_types["getUser"] == "method"
    # Verify 1-based inclusive Unicode character columns on single-line TS declaration
    role_sym = next(s for s in ts_parsed.symbols if s.symbol_name == "Role")
    assert role_sym.start_line == 4
    assert role_sym.end_line == 4
    assert role_sym.start_column == 1
    assert role_sym.end_column == len("export enum Role { Owner = 'owner', Viewer = 'viewer' }")
    assert any(
        r.relationship_type == "implements" and r.target_name == "Identifiable"
        for r in ts_parsed.relationships
    )


def test_malformed_file_handled_gracefully_and_large_function_splits_with_overlap() -> None:
    malformed = (
        "def valid_before(x: int) -> int:\n"
        "    return x + 1\n\n"
        "if True\n"
        "    broken = 1\n\n"
        "def valid_fn(x: int) -> int:\n"
        "    return x\n"
    )
    parsed_bad = parse_source_file(
        file_path="src/malformed.py", source_text=malformed, language="python"
    )
    assert parsed_bad.parse_status == "partial"
    assert len(parsed_bad.syntax_errors) >= 1
    assert any(s.symbol_name == "valid_before" for s in parsed_bad.symbols)
    assert any(s.symbol_name == "valid_fn" for s in parsed_bad.symbols)

    # Severely broken file still chunks safely without crashing or creating empty chunks
    severely_broken = "broken_expr = 1 +\n@@@ invalid syntax (((\n"
    parsed_severe = parse_source_file(
        file_path="src/severely_broken.py", source_text=severely_broken, language="python"
    )
    assert parsed_severe.parse_status == "partial"
    severe_chunks = generate_code_chunks(
        parsed=parsed_severe, source_text=severely_broken, branch="main"
    )
    assert len(severe_chunks) >= 1
    assert all(c.content.strip() for c in severe_chunks)

    # Large function (> 600 tokens) should split cleanly with overlap and preserved signature
    body_lines = [f"    total += value_{i} * {i}  # accumulating step {i}" for i in range(120)]
    large_src = "def huge_computation(seed: int) -> int:\n    total = seed\n" + "\n".join(
        body_lines
    ) + "\n    return total\n"
    parsed_large = parse_source_file(
        file_path="src/large.py", source_text=large_src, language="python"
    )
    chunks = generate_code_chunks(parsed=parsed_large, source_text=large_src, branch="main")
    split_chunks = [c for c in chunks if c.symbol_name == "huge_computation"]
    assert len(split_chunks) >= 2
    assert all(c.metadata.get("is_split_part") is True for c in split_chunks)
    assert all("def huge_computation" in c.embedding_text for c in split_chunks)
    # Overlap check: second chunk starts before or at first chunk's end_line
    assert split_chunks[1].start_line <= split_chunks[0].end_line


def test_fallback_chunker_for_markdown_produces_deterministic_non_empty_chunks() -> None:
    md_text = "\n".join(f"Line {i}: RepoMind documentation section details." for i in range(1, 140))
    parsed_md = parse_source_file(file_path="README.md", source_text=md_text, language="markdown")
    assert parsed_md.parser_type == "fallback"
    assert parsed_md.parse_status == "parsed"

    chunks = generate_code_chunks(parsed=parsed_md, source_text=md_text, branch="main")
    assert len(chunks) >= 2
    assert all(c.chunk_type == "text_block" for c in chunks)
    assert all(c.content.strip() for c in chunks)
    assert chunks[0].start_line == 1
    assert chunks[-1].end_line == 139


# --- End-to-End API, Secret Line Preservation, Idempotency, RBAC & Retry Tests ---


def test_end_to_end_stage3_parsing_explorer_secret_redaction_and_idempotency(
    stage3_env: tuple[Session, Path, Settings],
) -> None:
    db, _, settings = stage3_env
    owner_client = TestClient(app)
    outsider_client = TestClient(app)
    ws_id = _register_user(owner_client, email="ast-owner@example.com")
    _register_user(outsider_client, email="ast-outsider@example.com")

    aws_secret = "AKIAIOSFODNN7EXAMPLE"
    fixture_zip = _make_zip(
        {
            "demo/service.py": (
                "import logging\n\n"
                f'KEY = "{aws_secret}"\n\n'
                "class Greeter:\n"
                "    def hello(self, name: str) -> str:\n"
                "        return f'Hi {name}'\n"
            ),
            "demo/broken.py": "def oops(:\n    pass\n\ndef ok_after():\n    return 1\n",
            "demo/app.tsx": (
                "import React from 'react';\n"
                "export interface Props { title: string }\n"
                "export const Banner = (props: Props) => <div>{props.title}</div>;\n"
            ),
            "demo/README.md": "# Demo Repo\n\nExplains the demo architecture.\n",
            "demo/.env": "SECRET_TOKEN=never_expose_this_value\n",
        }
    )

    # 1. Stage 2 upload & ingest
    upload = owner_client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(owner_client),
        data={"workspace_id": ws_id, "name": "AST Demo"},
        files={"file": ("demo.zip", fixture_zip, "application/zip")},
    )
    assert upload.status_code == 202
    repo_id = upload.json()["repository"]["id"]
    ingest_job_id = upload.json()["job"]["id"]
    execute_ingestion_job(db, job_id=UUID(ingest_job_id), settings=settings)

    # 2. Trigger Stage 3 parsing
    parse_start = owner_client.post(
        f"/api/v1/repos/{repo_id}/parse",
        headers=_csrf_headers(owner_client),
    )
    assert parse_start.status_code == 202
    parse_job_id = parse_start.json()["id"]
    assert "celery_task_id" not in parse_start.json()

    # Outsider cannot access parsing or explorer endpoints (404)
    assert outsider_client.get(f"/api/v1/repos/{repo_id}/parsing-status").status_code == 404
    assert outsider_client.get(f"/api/v1/repos/{repo_id}/symbols").status_code == 404

    # 3. Execute parsing job (job ends in COMPLETED; repo milestone advances to ready_for_embedding)
    finished = execute_parsing_job(db, job_id=UUID(parse_job_id), settings=settings)
    assert finished.state == JobState.COMPLETED.value
    assert finished.progress_pct == 100

    # Verify RepositorySummary includes parsing_error_count
    repo_summary = owner_client.get(f"/api/v1/repos/{repo_id}").json()
    assert repo_summary["parsing_error_count"] == 1
    assert repo_summary["status"] == RepositoryStatus.READY_FOR_EMBEDDING.value

    # 4. Verify parsing status (distinct ready_for_embedding state + non-fatal malformed warning)
    status_res = owner_client.get(f"/api/v1/repos/{repo_id}/parsing-status")
    assert status_res.status_code == 200
    status_body = status_res.json()
    assert status_body["repository_status"] == RepositoryStatus.READY_FOR_EMBEDDING.value
    assert status_body["current_index_version"] is not None
    assert status_body["symbol_count"] >= 4
    assert status_body["chunk_count"] >= 4
    assert status_body["metadata"]["files_parsed_ast"] == 3
    assert status_body["metadata"]["files_fallback_chunked"] == 1
    assert status_body["metadata"]["files_with_errors"] == 1
    assert len(status_body["metadata"]["parsing_errors"]) >= 1
    assert status_body["last_parsed_at"].endswith("Z")

    # 5. Verify file content: redacted secrets preserve exact 1-based line numbers; .env blocked!
    files = owner_client.get(f"/api/v1/repos/{repo_id}/files").json()
    service_file = next(f for f in files if f["file_path"] == "service.py")
    env_file = next(f for f in files if f["file_path"] == ".env")
    readme_file = next(f for f in files if f["file_path"] == "README.md")
    assert service_file["parser_type"] == "tree_sitter"
    assert service_file["parse_status"] == "parsed"
    assert env_file["parser_type"] == "none"
    assert env_file["parse_status"] == "skipped"
    assert readme_file["parser_type"] == "fallback"
    assert readme_file["parse_status"] == "parsed"

    env_content = owner_client.get(f"/api/v1/repos/{repo_id}/files/{env_file['id']}/content")
    assert env_content.status_code == 403
    assert env_content.json()["error"]["code"] == "FILE_EXCLUDED_FOR_SECURITY"

    svc_content = owner_client.get(f"/api/v1/repos/{repo_id}/files/{service_file['id']}/content")
    assert svc_content.status_code == 200
    assert aws_secret not in svc_content.text
    assert "[REDACTED_SECRET]" in svc_content.json()["content"]

    # Line numbers match original file (Greeter is still on line 5, hello on line 6!)
    svc_symbols = owner_client.get(
        f"/api/v1/repos/{repo_id}/files/{service_file['id']}/symbols"
    ).json()
    greeter = next(s for s in svc_symbols if s["name"] == "Greeter")
    hello = next(s for s in svc_symbols if s["name"] == "hello")
    assert greeter["start_line"] == 5
    assert hello["start_line"] == 6
    assert hello["parent_symbol_id"] == greeter["id"]
    assert hello["citation_location"] == "service.py:L6-L7"

    # Symbol detail endpoint returns parent, children, relationships, and chunks
    greeter_detail = owner_client.get(
        f"/api/v1/repos/{repo_id}/symbols/{greeter['id']}"
    ).json()
    assert len(greeter_detail["children"]) == 1
    assert greeter_detail["children"][0]["name"] == "hello"

    # File chunks & imports endpoints (verify symbol_ids array links both class & method!)
    svc_chunks = owner_client.get(
        f"/api/v1/repos/{repo_id}/files/{service_file['id']}/chunks"
    ).json()
    assert len(svc_chunks) >= 2
    assert all(aws_secret not in ch["content"] for ch in svc_chunks)
    greeter_chunk = next(ch for ch in svc_chunks if greeter["id"] in ch["symbol_ids"])
    assert hello["id"] in greeter_chunk["symbol_ids"]

    svc_imports = owner_client.get(
        f"/api/v1/repos/{repo_id}/files/{service_file['id']}/imports"
    ).json()
    assert len(svc_imports) == 1
    assert svc_imports[0]["source_module"] == "logging"

    # 6. Idempotency: re-running parsing replaces index version cleanly without duplicate rows
    count_symbols_v1 = db.scalar(
        select(func.count(CodeSymbol.id)).where(CodeSymbol.repository_id == UUID(repo_id))
    )
    count_chunks_v1 = db.scalar(
        select(func.count(CodeChunk.id)).where(CodeChunk.repository_id == UUID(repo_id))
    )
    first_version = status_body["current_index_version"]

    reparse = owner_client.post(
        f"/api/v1/repos/{repo_id}/parse",
        headers=_csrf_headers(owner_client),
    )
    assert reparse.status_code == 202
    execute_parsing_job(db, job_id=UUID(reparse.json()["id"]), settings=settings)

    status_v2 = owner_client.get(f"/api/v1/repos/{repo_id}/parsing-status").json()
    assert status_v2["current_index_version"] != first_version
    assert (
        db.scalar(
            select(func.count(CodeSymbol.id)).where(CodeSymbol.repository_id == UUID(repo_id))
        )
        == count_symbols_v1
    )
    assert (
        db.scalar(
            select(func.count(CodeChunk.id)).where(CodeChunk.repository_id == UUID(repo_id))
        )
        == count_chunks_v1
    )


def test_celery_parse_task_retry_exhaustion(
    stage3_env: tuple[Session, Path, Settings],
) -> None:
    from app.workers.tasks import parse_repository_task

    db, _, settings = stage3_env
    client = TestClient(app)
    ws_id = _register_user(client, email="parse-retry@example.com")

    zip_bytes = _make_zip({"mod.py": "def fn():\n    return 42\n"})
    upload = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Parse Retry"},
        files={"file": ("mod.zip", zip_bytes, "application/zip")},
    )
    repo_id = upload.json()["repository"]["id"]
    execute_ingestion_job(db, job_id=UUID(upload.json()["job"]["id"]), settings=settings)

    parse_res = client.post(f"/api/v1/repos/{repo_id}/parse", headers=_csrf_headers(client))
    parse_job_id = parse_res.json()["id"]

    job = db.get(IndexingJob, UUID(parse_job_id))
    assert job is not None
    job.max_retries = 0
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
            "app.workers.tasks.execute_parsing_job",
            side_effect=TransientIngestionError("Storage volume temporarily unavailable"),
        ),
        patch("app.workers.tasks.publish_job_event", return_value="1-0"),
    ):
        result = parse_repository_task.run(parse_job_id)

    assert result["state"] == JobState.FAILED.value
    refreshed = db.get(IndexingJob, UUID(parse_job_id))
    assert refreshed is not None
    assert refreshed.error_code == "PARSE_RETRIES_EXHAUSTED"


def test_viewer_rbac_and_parsing_job_cancellation(
    stage3_env: tuple[Session, Path, Settings],
) -> None:
    db, _, settings = stage3_env
    owner_client = TestClient(app)
    viewer_client = TestClient(app)
    ws_id = _register_user(owner_client, email="rbac-parse-owner@example.com")
    _register_user(viewer_client, email="rbac-parse-viewer@example.com")

    # Add viewer to owner's workspace with VIEWER role
    invite = owner_client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        headers=_csrf_headers(owner_client),
        json={"email": "rbac-parse-viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201

    zip_bytes = _make_zip({"calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n"})
    upload = owner_client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(owner_client),
        data={"workspace_id": ws_id, "name": "RBAC Repo"},
        files={"file": ("calc.zip", zip_bytes, "application/zip")},
    )
    assert upload.status_code == 202
    repo_id = upload.json()["repository"]["id"]
    execute_ingestion_job(db, job_id=UUID(upload.json()["job"]["id"]), settings=settings)

    # VIEWER cannot trigger parsing (403), but can inspect parsing status (200)
    viewer_parse = viewer_client.post(
        f"/api/v1/repos/{repo_id}/parse",
        headers=_csrf_headers(viewer_client),
    )
    assert viewer_parse.status_code == 403
    assert viewer_client.get(f"/api/v1/repos/{repo_id}/parsing-status").status_code == 200

    # Cooperative cancellation before execution cleanly cancels the job
    owner_parse = owner_client.post(
        f"/api/v1/repos/{repo_id}/parse",
        headers=_csrf_headers(owner_client),
    )
    assert owner_parse.status_code == 202
    parse_job_id = owner_parse.json()["id"]

    cancel_res = owner_client.post(
        f"/api/v1/jobs/{parse_job_id}/cancel",
        headers=_csrf_headers(owner_client),
    )
    assert cancel_res.status_code == 200

    finished = execute_parsing_job(db, job_id=UUID(parse_job_id), settings=settings)
    assert finished.state == JobState.CANCELLED.value
