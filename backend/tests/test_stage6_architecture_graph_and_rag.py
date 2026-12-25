"""Stage 6 tests: Architecture Graph construction, resolution, versioning, traversal, RAG & RBAC."""

from __future__ import annotations

import hashlib
import io
import math
import zipfile
from collections.abc import Generator, Iterator, Sequence
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.rate_limit import default_rate_limiter
from app.main import app
from app.models.chat import ChatRunStatus
from app.models.graph import (
    GraphBuildJob,
    GraphBuildStatus,
    GraphEdge,
    GraphIndexVersion,
    GraphNode,
    GraphNodeType,
    GraphRelationshipType,
    GraphVersionStatus,
)
from app.rag.llm import (
    BaseLLMAdapter,
    LLMMessage,
    LLMModelInfo,
    LLMRouter,
    LLMStreamChunk,
    LLMUsage,
)
from app.services.chat_events import set_chat_redis_client_override
from app.services.chat_service import execute_chat_run
from app.services.graph import (
    execute_graph_build_job,
    set_graph_redis_override,
    traverse_neighborhood,
)
from app.services.indexing_service import execute_indexing_job
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import execute_ingestion_job


class _FakeRedis:
    def __init__(self) -> None:
        self._kv: dict[str, str] = {}
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = {}

    def get(self, key: str) -> str | None:
        return self._kv.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self._kv[key] = value
        return True

    def delete(self, key: str) -> int:
        return 1 if self._kv.pop(key, None) is not None else 0

    def incr(self, key: str) -> int:
        val = int(self._kv.get(key, "0")) + 1
        self._kv[key] = str(val)
        return val

    def expire(self, key: str, seconds: int) -> bool:
        return True

    def ttl(self, key: str) -> int:
        return 60

    def xadd(self, stream_key: str, fields: dict[str, str], **kwargs) -> str:
        entries = self._streams.setdefault(stream_key, [])
        entry_id = f"{len(entries) + 1}-0"
        entries.append((entry_id, dict(fields)))
        return entry_id

    def xread(self, streams: dict[str, str], block: int = 0, count: int = 100):
        out = []
        for stream_key, last_id in streams.items():
            entries = self._streams.get(stream_key, [])
            if last_id in ("0-0", "0"):
                matched = entries[:count]
            else:
                last_seq = int(last_id.split("-")[0])
                matched = [e for e in entries if int(e[0].split("-")[0]) > last_seq][:count]
            if matched:
                out.append((stream_key, matched))
        return out


class _DeterministicEmbedder:
    model_name = "BAAI/bge-small-en-v1.5"
    model_version = "v1.5"
    embedding_dim = 384

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.embedding_dim
        for tok in text.lower().replace("_", " ").split():
            h = int(hashlib.sha256(tok.encode("utf-8")).hexdigest()[:8], 16)
            vec[h % self.embedding_dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_passages(
        self, texts: Sequence[str], *, batch_size: int = 32, progress_callback=None
    ) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._vec(query)


class _DeterministicReranker:
    model_name = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    model_version = "v2"

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        return [
            float(sum(1 for t in set(q.lower().split()) if t in d.lower()))
            for q, d in pairs
        ]


class _ScriptedGemini(BaseLLMAdapter):
    provider = "gemini"

    def __init__(self) -> None:
        self.last_messages: list[LLMMessage] = []

    def is_configured(self) -> bool:
        return True

    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        return LLMModelInfo(provider="gemini", model=model or "gemini-3.5-flash-lite")

    def generate_text(self, messages, **kwargs):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    def stream_text(
        self, messages: Sequence[LLMMessage], **kwargs
    ) -> Iterator[LLMStreamChunk]:
        self.last_messages = list(messages)
        yield LLMStreamChunk(
            delta="Authentication invokes helper logic [E1] and token verification [E2].",
            provider="gemini",
            model="gemini-3.5-flash-lite",
        )
        yield LLMStreamChunk(
            is_final=True,
            provider="gemini",
            model="gemini-3.5-flash-lite",
            usage=LLMUsage(
                input_tokens=410,
                output_tokens=32,
                total_tokens=442,
                source="provider_reported",
            ),
            finish_reason="stop",
        )

    def generate_structured(self, messages, *, response_schema, **kwargs):  # type: ignore[no-untyped-def]
        raise NotImplementedError


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("repomind_csrf_token")
    if not token:
        res = client.get("/api/v1/auth/csrf")
        token = res.json()["csrf_token"]
    return {"X-CSRF-Token": token}


def _register_user(client: TestClient, *, email: str) -> str:
    res = client.post(
        "/api/v1/auth/register",
        headers=_csrf_headers(client),
        json={
            "full_name": email.split("@")[0].title(),
            "email": email,
            "password": "StrongPassword123!",
            "confirm_password": "StrongPassword123!",
            "terms_accepted": True,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["workspaces"][0]["id"]


@pytest.fixture()
def stage6_env(
    tmp_path: Path,
) -> Generator[tuple[Session, _FakeRedis, Settings], None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_local()

    fake_redis = _FakeRedis()
    default_rate_limiter._client = fake_redis
    test_settings = Settings(
        app_env="test",
        repo_workspace_dir=str(tmp_path / "repos"),
        jwt_secret_key=SecretStr("stage6-jwt-secret-key-minimum-32-chars!!"),
        gemini_api_key=SecretStr("fake-gemini-key-stage6"),
        gemini_model="gemini-3.5-flash-lite",
        llm_provider="gemini",
        llm_fallback_provider="none",
        cookie_secure=False,
        rate_limit_login_per_minute=100,
        rate_limit_register_per_minute=100,
        rate_limit_graph_rebuild_per_minute=100,
        rate_limit_graph_expand_per_minute=100,
    )

    def _override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    set_chat_redis_client_override(fake_redis)
    set_graph_redis_override(fake_redis)

    patches = [
        patch("app.core.config.get_settings", return_value=test_settings),
        patch("app.core.secret_scanner.get_settings", return_value=test_settings),
        patch("app.services.repository_service.get_settings", return_value=test_settings),
        patch("app.services.parsing_service.get_settings", return_value=test_settings),
        patch("app.services.indexing_service.get_settings", return_value=test_settings),
        patch("app.services.chat_service.get_settings", return_value=test_settings),
        patch("app.services.zip_service.get_settings", return_value=test_settings),
        patch("app.services.graph.graph_service.get_settings", return_value=test_settings),
        patch("app.services.graph.graph_expansion.get_settings", return_value=test_settings),
        patch("app.services.graph.graph_statistics.get_settings", return_value=test_settings),
        patch("app.api.v1.graph.get_settings", return_value=test_settings),
        patch("app.services.repository_service._dispatch_ingestion_task", return_value=None),
        patch("app.services.repository_service._dispatch_cleanup_task", return_value=None),
        patch("app.services.parsing_service._dispatch_parse_task", return_value=None),
        patch("app.services.indexing_service._dispatch_index_task", return_value=None),
        patch("app.services.chat_service._dispatch_chat_task", return_value=None),
        patch("app.services.graph.graph_service._dispatch_graph_build_task", return_value=None),
        patch("app.services.repository_service.publish_job_event", return_value="1-0"),
        patch("app.services.parsing_service.publish_job_event", return_value="2-0"),
        patch("app.services.indexing_service.publish_job_event", return_value="3-0"),
        patch("app.services.repository_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.parsing_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.indexing_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.repository_service.clear_job_cancel", return_value=None),
        patch("app.services.parsing_service.clear_job_cancel", return_value=None),
        patch("app.services.indexing_service.clear_job_cancel", return_value=None),
        patch("app.api.v1.chat.SessionLocal", session_local),
    ]
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        yield db, fake_redis, test_settings

    app.dependency_overrides.clear()
    default_rate_limiter._client = None
    set_chat_redis_client_override(None)
    set_graph_redis_override(None)
    db.close()
    engine.dispose()


def _ingest_parse_and_index(
    client: TestClient,
    db: Session,
    settings: Settings,
    *,
    ws_id: str,
    name: str,
    files: dict[str, str],
    run_index: bool = True,
) -> str:
    upload = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": name},
        files={"file": (f"{name}.zip", _make_zip(files), "application/zip")},
    )
    assert upload.status_code == 202, upload.text
    repo_id = upload.json()["repository"]["id"]
    execute_ingestion_job(db, job_id=UUID(upload.json()["job"]["id"]), settings=settings)

    parse_res = client.post(f"/api/v1/repos/{repo_id}/parse", headers=_csrf_headers(client))
    assert parse_res.status_code == 202, parse_res.text
    execute_parsing_job(db, job_id=UUID(parse_res.json()["id"]), settings=settings)

    if run_index:
        idx_res = client.post(f"/api/v1/repos/{repo_id}/index", headers=_csrf_headers(client))
        assert idx_res.status_code == 202, idx_res.text
        execute_indexing_job(
            db,
            job_id=UUID(idx_res.json()["id"]),
            embedder=_DeterministicEmbedder(),
            settings=settings,
        )
    return repo_id


# --- 1. Graph Construction, Resolution, MultiDiGraph, Versioning, Traversal & Security ---


def test_stage6_graph_construction_resolution_versioning_traversal_and_security(
    stage6_env: tuple[Session, _FakeRedis, Settings],
) -> None:
    db, _redis, settings = stage6_env
    owner = TestClient(app)
    viewer = TestClient(app)
    outsider = TestClient(app)
    ws_id = _register_user(owner, email="graph-owner@example.com")
    _register_user(viewer, email="graph-viewer@example.com")
    _register_user(outsider, email="graph-outsider@example.com")

    # Invite viewer to workspace
    inv = owner.post(
        f"/api/v1/workspaces/{ws_id}/members",
        headers=_csrf_headers(owner),
        json={"email": "graph-viewer@example.com", "role": "viewer"},
    )
    assert inv.status_code == 201

    # Multi-language fixture covering Python, TypeScript, inheritance, calls, cycles,
    # ambiguous names, unresolved external imports, unsupported files, malformed syntax, & secrets
    repo_files = {
        "src/auth/base.py": (
            "class BaseAuth:\n"
            "    def verify_session(self, token: str) -> bool:\n"
            "        return bool(token)\n"
        ),
        "src/auth/tokens.py": (
            "from . import service\n\n"
            "__all__ = ['decode_jwt_payload']\n\n"
            "def decode_jwt_payload(raw: str) -> dict:\n"
            "    return {'sub': raw}\n\n"
            "def shared_helper() -> int:\n"
            "    return 1\n"
        ),
        "src/auth/service.py": (
            "import external_nonexistent_pkg\n"
            "from .base import BaseAuth\n"
            "from .tokens import decode_jwt_payload\n\n"
            "class AuthenticationService(BaseAuth):\n"
            "    def login(self, token: str) -> dict:\n"
            "        self.verify_session(token)\n"
            "        return decode_jwt_payload(token)\n\n"
            "def shared_helper() -> int:\n"
            "    return 2\n\n"
            "def caller_ambiguous() -> int:\n"
            "    return shared_helper()\n"
        ),
        "src/web/client.ts": (
            "export interface AuthUser {\n"
            "  id: string;\n"
            "}\n\n"
            "export type SessionToken = string;\n\n"
            "export function fetchCurrentUser(token: SessionToken): AuthUser {\n"
            "  return { id: token };\n"
            "}\n"
        ),
        "src/web/app.ts": (
            "import { fetchCurrentUser, AuthUser } from './client';\n\n"
            "export function bootApp(raw: string): AuthUser {\n"
            "  return fetchCurrentUser(raw);\n"
            "}\n"
        ),
        "src/broken/malformed.py": "def broken_fn(:\n    pass\n",
        "docs/notes.md": (
            "# Architecture Notes\nUnsupported language file preserved as file node.\n"
        ),
        ".env": "SECRET_KEY=AKIAIOSFODNN7EXAMPLE\n",
    }

    repo_id = _ingest_parse_and_index(
        owner, db, settings, ws_id=ws_id, name="GraphDemo", files=repo_files
    )

    # Before graph build: overview reports NOT_BUILT honestly
    pre_ov = owner.get(f"/api/v1/repos/{repo_id}/graph")
    assert pre_ov.status_code == 200
    assert pre_ov.json()["graph_available"] is False
    assert pre_ov.json()["build_status"] == "NOT_BUILT"

    # Security: viewer cannot rebuild (403), outsider gets 404, missing CSRF gets 403
    assert (
        viewer.post(
            f"/api/v1/repos/{repo_id}/graph/rebuild", headers=_csrf_headers(viewer)
        ).status_code
        == 403
    )
    assert (
        outsider.post(
            f"/api/v1/repos/{repo_id}/graph/rebuild", headers=_csrf_headers(outsider)
        ).status_code
        == 404
    )
    assert owner.post(f"/api/v1/repos/{repo_id}/graph/rebuild").status_code == 403

    # Trigger async build (202 Accepted)
    rb1 = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": False},
    )
    assert rb1.status_code == 202
    job1_id = UUID(rb1.json()["job"]["id"])

    # Duplicate active build is blocked (409)
    dup_rb = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": False},
    )
    assert dup_rb.status_code == 409

    # Execute Celery graph build worker pipeline
    done_job1 = execute_graph_build_job(db, job_id=job1_id, settings=settings)
    assert done_job1.status == GraphBuildStatus.COMPLETED.value
    assert done_job1.progress_pct == 100

    # Verify overview, statistics, and all node & relationship types
    ov = owner.get(f"/api/v1/repos/{repo_id}/graph").json()
    assert ov["graph_available"] is True
    assert ov["is_stale"] is False
    assert ov["active_version"]["source_revision"].startswith("zip:")
    stats = ov["statistics"]
    assert stats["files_count"] >= 6
    assert stats["modules_count"] >= 2
    assert stats["classes_count"] >= 2
    assert stats["methods_count"] >= 2
    assert stats["functions_count"] >= 3
    assert stats["interfaces_count"] >= 1
    assert stats["types_count"] >= 1
    assert stats["contains_edges"] > 0
    assert stats["defines_edges"] > 0
    assert stats["import_edges"] >= 3
    assert stats["export_edges"] >= 3
    assert stats["call_edges"] >= 3
    assert stats["inheritance_edges"] >= 1
    assert stats["reference_edges"] >= 1
    assert stats["unresolved_relationships"] >= 1  # external_nonexistent_pkg

    # Secret-excluded .env file MUST NOT appear as a graph node!
    all_nodes_res = owner.get(f"/api/v1/repos/{repo_id}/graph/nodes?limit=200")
    assert all_nodes_res.status_code == 200
    all_nodes = all_nodes_res.json()["items"]
    assert all(n["file_path"] != ".env" for n in all_nodes)
    # Unsupported .md file is preserved at file level
    assert any(n["file_path"] == "docs/notes.md" and n["node_type"] == "file" for n in all_nodes)
    # Function nested inside class is strictly represented as `method`
    login_node = next(n for n in all_nodes if n["name"] == "login")
    assert login_node["node_type"] == GraphNodeType.METHOD.value
    # Stable deterministic node IDs
    v1_login_id = login_node["id"]
    v1_version_key = ov["active_version"]["version_key"]

    # Check MultiDiGraph edges: multiple relationship types between the same nodes exist
    all_edges = owner.get(f"/api/v1/repos/{repo_id}/graph/edges?limit=300").json()["items"]
    pair_rels: dict[tuple[str, str], set[str]] = {}
    for e in all_edges:
        pair_rels.setdefault((e["source_node_id"], e["target_node_id"]), set()).add(
            e["relation_type"]
        )
    assert any(len(rels) >= 2 for rels in pair_rels.values())

    # Check specific static relationships: login CALLS decode_jwt_payload & verify_session;
    # AuthenticationService INHERITS BaseAuth; bootApp CALLS fetchCurrentUser
    decode_node = next(n for n in all_nodes if n["name"] == "decode_jwt_payload")
    verify_node = next(n for n in all_nodes if n["name"] == "verify_session")
    auth_cls = next(n for n in all_nodes if n["name"] == "AuthenticationService")
    base_cls = next(n for n in all_nodes if n["name"] == "BaseAuth")
    boot_fn = next(n for n in all_nodes if n["name"] == "bootApp")
    fetch_fn = next(n for n in all_nodes if n["name"] == "fetchCurrentUser")

    assert any(
        e["source_node_id"] == login_node["id"]
        and e["target_node_id"] == decode_node["id"]
        and e["relation_type"] == GraphRelationshipType.CALLS.value
        for e in all_edges
    )
    assert any(
        e["source_node_id"] == login_node["id"]
        and e["target_node_id"] == verify_node["id"]
        and e["relation_type"] == GraphRelationshipType.CALLS.value
        for e in all_edges
    )
    assert any(
        e["source_node_id"] == auth_cls["id"]
        and e["target_node_id"] == base_cls["id"]
        and e["relation_type"] == GraphRelationshipType.INHERITS.value
        for e in all_edges
    )
    assert any(
        e["source_node_id"] == boot_fn["id"]
        and e["target_node_id"] == fetch_fn["id"]
        and e["relation_type"] == GraphRelationshipType.CALLS.value
        for e in all_edges
    )

    # Viewer CAN read graph endpoints; outsider gets 404 on every graph endpoint
    assert viewer.get(f"/api/v1/repos/{repo_id}/graph").status_code == 200
    assert viewer.get(f"/api/v1/repos/{repo_id}/graph/statistics").status_code == 200
    assert (
        viewer.get(f"/api/v1/repos/{repo_id}/graph/nodes/{login_node['id']}").status_code == 200
    )
    assert outsider.get(f"/api/v1/repos/{repo_id}/graph").status_code == 404
    assert outsider.get(f"/api/v1/repos/{repo_id}/graph/nodes").status_code == 404
    assert outsider.get(f"/api/v1/repos/{repo_id}/graph/edges").status_code == 404
    assert outsider.get(f"/api/v1/repos/{repo_id}/graph/statistics").status_code == 404
    assert (
        outsider.post(
            f"/api/v1/repos/{repo_id}/graph/expand",
            headers=_csrf_headers(outsider),
            json={"seed_node_ids": [login_node["id"]]},
        ).status_code
        == 404
    )

    # Invalid node ID -> 404; excessive depth/max_nodes -> 422
    assert owner.get(f"/api/v1/repos/{repo_id}/graph/nodes/gn_nonexistent").status_code == 404
    assert (
        owner.get(
            f"/api/v1/repos/{repo_id}/graph/nodes/{login_node['id']}/neighbors?max_depth=99"
        ).status_code
        == 422
    )
    assert (
        owner.get(
            f"/api/v1/repos/{repo_id}/graph/nodes/{login_node['id']}/neighbors?max_nodes=9999"
        ).status_code
        == 422
    )

    # Bounded, cycle-safe, deterministic traversal (service.py <-> tokens.py cycle!)
    nbr_out = owner.get(
        f"/api/v1/repos/{repo_id}/graph/nodes/{login_node['id']}/neighbors"
        "?direction=outgoing&relation_type=CALLS&max_depth=2&max_nodes=10"
    )
    assert nbr_out.status_code == 200
    nbr_ids = {n["id"] for n in nbr_out.json()["nodes"]}
    assert decode_node["id"] in nbr_ids
    assert verify_node["id"] in nbr_ids

    # Truncation bound check (max_nodes=2)
    active_ver_row = db.scalar(
        select(GraphIndexVersion).where(
            GraphIndexVersion.repository_id == UUID(repo_id),
            GraphIndexVersion.is_active.is_(True),
        )
    )
    assert active_ver_row is not None
    tr_small = traverse_neighborhood(
        db,
        repository_id=UUID(repo_id),
        workspace_id=UUID(ws_id),
        graph_version_id=active_ver_row.id,
        seed_node_ids=[login_node["id"]],
        direction="both",
        max_depth=3,
        max_nodes=2,
    )
    assert len(tr_small.nodes) <= 2
    assert tr_small.truncated is True

    # Rebuilding same revision without force_rebuild returns already_up_to_date=True
    noop_rb = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": False},
    )
    assert noop_rb.status_code == 202
    assert noop_rb.json()["already_up_to_date"] is True

    # Force rebuild atomically publishes v2 with identical stable node IDs & supersedes v1
    rb2 = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": True},
    )
    assert rb2.status_code == 202
    assert rb2.json()["already_up_to_date"] is False
    done_job2 = execute_graph_build_job(db, job_id=UUID(rb2.json()["job"]["id"]), settings=settings)
    assert done_job2.status == GraphBuildStatus.COMPLETED.value

    ov2 = owner.get(f"/api/v1/repos/{repo_id}/graph").json()
    v2_version_key = ov2["active_version"]["version_key"]
    assert v2_version_key != v1_version_key
    v2_login = next(
        n
        for n in owner.get(f"/api/v1/repos/{repo_id}/graph/nodes?q=login").json()["items"]
        if n["name"] == "login"
    )
    assert v2_login["id"] == v1_login_id  # Stable node ID across same revision rebuild!

    # Failed rebuild MUST NOT destroy the previously published active v2 graph!
    rb3 = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": True},
    )
    with patch(
        "app.services.graph.graph_service.build_repository_multidigraph",
        side_effect=RuntimeError("simulated builder crash"),
    ):
        failed_job3 = execute_graph_build_job(
            db, job_id=UUID(rb3.json()["job"]["id"]), settings=settings
        )
    assert failed_job3.status == GraphBuildStatus.FAILED.value
    ov_after_fail = owner.get(f"/api/v1/repos/{repo_id}/graph").json()
    assert ov_after_fail["graph_available"] is True
    assert ov_after_fail["active_version"]["version_key"] == v2_version_key

    # Job cancellation test
    rb4 = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": True},
    )
    j4_id = rb4.json()["job"]["id"]
    cancel_res = owner.post(
        f"/api/v1/repos/{repo_id}/graph/jobs/{j4_id}/cancel",
        headers=_csrf_headers(owner),
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == GraphBuildStatus.CANCELLED.value

    # Repository deletion cleans up all graph nodes, edges, jobs & versions
    del_repo = owner.delete(f"/api/v1/repos/{repo_id}", headers=_csrf_headers(owner))
    assert del_repo.status_code == 200
    assert db.scalars(select(GraphNode).where(GraphNode.repository_id == UUID(repo_id))).all() == []
    assert db.scalars(select(GraphEdge).where(GraphEdge.repository_id == UUID(repo_id))).all() == []
    assert (
        db.scalars(
            select(GraphIndexVersion).where(GraphIndexVersion.repository_id == UUID(repo_id))
        ).all()
        == []
    )
    assert (
        db.scalars(
            select(GraphBuildJob).where(GraphBuildJob.repository_id == UUID(repo_id))
        ).all()
        == []
    )


# --- 2. Graph-Enhanced RAG Integration, Fallback, Provenance & Citation Correctness ---


def test_stage6_graph_enhanced_rag_chat_integration_fallbacks_and_metrics(
    stage6_env: tuple[Session, _FakeRedis, Settings],
) -> None:
    db, _redis, settings = stage6_env
    owner = TestClient(app)
    ws_id = _register_user(owner, email="graph-rag@example.com")

    # Query targets `authenticate_request` in handler.py, which statically calls
    # `verify_signature_crypto` in crypto_helper.py (different terminology so pure top_k=1
    # retrieval only fetches handler.py, while Graph Expansion discovers crypto_helper.py!)
    repo_files = {
        "app/crypto_helper.py": (
            "def verify_signature_crypto(raw_bytes: str) -> bool:\n"
            "    '''Cryptographic HMAC digest verification helper.'''\n"
            "    return len(raw_bytes) > 10\n"
        ),
        "app/handler.py": (
            "from .crypto_helper import verify_signature_crypto\n\n"
            "def authenticate_request(incoming_header: str) -> bool:\n"
            "    '''Main login gateway entry point for incoming HTTP requests.'''\n"
            "    return verify_signature_crypto(incoming_header)\n"
        ),
    }

    repo_id = _ingest_parse_and_index(
        owner, db, settings, ws_id=ws_id, name="GraphRAGRepo", files=repo_files
    )

    # Chat configuration now advertises graph_expansion_available=True
    cfg_res = owner.get(f"/api/v1/chat/configuration?workspace_id={ws_id}")
    assert cfg_res.status_code == 200
    assert cfg_res.json()["graph_expansion_available"] is True

    embedder = _DeterministicEmbedder()
    reranker = _DeterministicReranker()
    gemini = _ScriptedGemini()
    router = LLMRouter(
        adapters={"gemini": gemini, "openai": gemini, "ollama": gemini},
        default_provider="gemini",
        fallback_provider=None,
    )

    # Case A: Graph expansion ENABLED before graph is built -> graceful `unavailable` fallback!
    r_unavail = owner.post(
        "/api/v1/chat/runs",
        headers=_csrf_headers(owner),
        json={
            "repository_id": repo_id,
            "question": "How does authenticate_request process incoming login gateway headers?",
            "provider": "gemini",
            "retrieval_settings": {
                "mode": "hybrid",
                "top_k": 1,
                "enable_graph_expansion": True,
            },
        },
    )
    assert r_unavail.status_code == 201
    run_unavail = execute_chat_run(
        db,
        run_id=UUID(r_unavail.json()["id"]),
        llm_router=router,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
    )
    assert run_unavail.status == ChatRunStatus.COMPLETED.value, (
        f"{run_unavail.error_code}: {run_unavail.error_message}"
    )
    run_unavail_api = owner.get(f"/api/v1/chat/runs/{run_unavail.id}").json()
    assert run_unavail_api["metrics"]["graph_expansion_status"] == "unavailable"
    assert len(run_unavail_api["metrics"]["graph_warnings"]) >= 1

    # Now build and publish the architecture graph!
    rb = owner.post(
        f"/api/v1/repos/{repo_id}/graph/rebuild",
        headers=_csrf_headers(owner),
        json={"force_rebuild": False},
    )
    assert rb.status_code == 202
    execute_graph_build_job(db, job_id=UUID(rb.json()["job"]["id"]), settings=settings)

    # Case B: Graph expansion DISABLED -> runs standard Stage 4/5 pipeline untouched
    r_disabled = owner.post(
        "/api/v1/chat/runs",
        headers=_csrf_headers(owner),
        json={
            "repository_id": repo_id,
            "question": "How does authenticate_request process incoming login gateway headers?",
            "provider": "gemini",
            "retrieval_settings": {
                "mode": "hybrid",
                "top_k": 1,
                "enable_graph_expansion": False,
            },
        },
    )
    run_disabled = execute_chat_run(
        db,
        run_id=UUID(r_disabled.json()["id"]),
        llm_router=router,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
    )
    m_disabled = owner.get(f"/api/v1/chat/runs/{run_disabled.id}").json()["metrics"]
    assert m_disabled["graph_expansion_status"] == "disabled"
    assert m_disabled["graph_expanded_chunk_count"] == 0

    # Case C: Graph expansion ENABLED -> discovers crypto_helper.py chunk via CALLS edge!
    r_enabled = owner.post(
        "/api/v1/chat/runs",
        headers=_csrf_headers(owner),
        json={
            "repository_id": repo_id,
            "question": "How does authenticate_request process incoming login gateway headers?",
            "provider": "gemini",
            "retrieval_settings": {
                "mode": "hybrid",
                "top_k": 1,
                "enable_graph_expansion": True,
            },
        },
    )
    run_enabled = execute_chat_run(
        db,
        run_id=UUID(r_enabled.json()["id"]),
        llm_router=router,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
    )
    assert run_enabled.status == ChatRunStatus.COMPLETED.value
    run_enabled_api = owner.get(f"/api/v1/chat/runs/{run_enabled.id}").json()
    m_en = run_enabled_api["metrics"]
    assert m_en["graph_expansion_status"] == "applied"
    assert m_en["original_retrieved_chunk_count"] == 1
    assert m_en["graph_expanded_chunk_count"] >= 1
    assert m_en["context_chunk_count"] >= 2
    assert m_en["graph_nodes_visited"] >= 2
    assert m_en["graph_edges_traversed"] >= 1
    assert m_en["graph_version_used"] is not None
    assert m_en["graph_traversal_latency_ms"] is not None

    # Verify citations point to REAL indexed chunks (never raw graph nodes) & include both files!
    conv_detail = owner.get(
        f"/api/v1/conversations/{run_enabled.conversation_id}"
    ).json()
    assistant_msg = conv_detail["messages"][-1]
    cited_paths = {c["file_path"] for c in assistant_msg["citations"]}
    assert "handler.py" in cited_paths
    assert "crypto_helper.py" in cited_paths
    for c in assistant_msg["citations"]:
        assert c["chunk_id"] is not None
        assert c["start_line"] >= 1

    # Verify POST /graph/expand API directly returns bounded nodes & chunks
    handler_node = next(
        n
        for n in owner.get(f"/api/v1/repos/{repo_id}/graph/nodes?q=authenticate_request").json()[
            "items"
        ]
        if n["name"] == "authenticate_request"
    )
    exp_res = owner.post(
        f"/api/v1/repos/{repo_id}/graph/expand",
        headers=_csrf_headers(owner),
        json={"seed_node_ids": [handler_node["id"]], "max_depth": 2, "max_expanded_chunks": 5},
    )
    assert exp_res.status_code == 200
    exp_body = exp_res.json()
    assert exp_body["status"] == "applied"
    assert any(c["file_path"] == "crypto_helper.py" for c in exp_body["expanded_chunks"])

    # Case D: Graph traversal failure falls back cleanly without breaking chat!
    r_fail_fb = owner.post(
        "/api/v1/chat/runs",
        headers=_csrf_headers(owner),
        json={
            "repository_id": repo_id,
            "question": "How does authenticate_request work?",
            "provider": "gemini",
            "retrieval_settings": {"mode": "hybrid", "top_k": 1, "enable_graph_expansion": True},
        },
    )
    with patch(
        "app.services.graph.graph_expansion.traverse_neighborhood",
        side_effect=RuntimeError("transient traversal error"),
    ):
        run_fb = execute_chat_run(
            db,
            run_id=UUID(r_fail_fb.json()["id"]),
            llm_router=router,
            embedder=embedder,
            reranker=reranker,
            settings=settings,
        )
    assert run_fb.status == ChatRunStatus.COMPLETED.value
    m_fb = owner.get(f"/api/v1/chat/runs/{run_fb.id}").json()["metrics"]
    assert m_fb["graph_expansion_status"] == "failed_fallback"
    assert m_fb["graph_expanded_chunk_count"] == 0

    # Case E: Stale graph version (revision mismatch) -> safely skipped with warning!
    active_ver = db.scalar(
        select(GraphIndexVersion).where(
            GraphIndexVersion.repository_id == UUID(repo_id),
            GraphIndexVersion.is_active.is_(True),
            GraphIndexVersion.build_status == GraphVersionStatus.PUBLISHED.value,
        )
    )
    assert active_ver is not None
    active_ver.source_revision = "zip:outdated_revision_hash"
    db.commit()

    r_stale = owner.post(
        "/api/v1/chat/runs",
        headers=_csrf_headers(owner),
        json={
            "repository_id": repo_id,
            "question": "How does authenticate_request work?",
            "provider": "gemini",
            "retrieval_settings": {"mode": "hybrid", "top_k": 1, "enable_graph_expansion": True},
        },
    )
    run_stale = execute_chat_run(
        db,
        run_id=UUID(r_stale.json()["id"]),
        llm_router=router,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
    )
    assert run_stale.status == ChatRunStatus.COMPLETED.value
    m_stale = owner.get(f"/api/v1/chat/runs/{run_stale.id}").json()["metrics"]
    assert m_stale["graph_expansion_status"] == "stale"
    assert any("stale" in w.lower() for w in m_stale["graph_warnings"])
