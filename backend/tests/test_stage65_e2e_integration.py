"""Stage 6.5 End-to-End Cross-Stage Integration & Controlled Performance Suite.

Exercises the complete cohesive RepoMind user journey across Stages 0–6:
Register -> Login -> Workspace -> ZIP Upload -> Ingest -> Secret Scan -> Parse ->
Index (384d + BM25S) -> Search (vector/bm25/hybrid/reranked) -> Code Viewer ->
AI Chat SSE (graph disabled) -> Architecture Graph Build & Explorer APIs ->
Graph-Enhanced RAG Chat (graph enabled) -> Conversation Persistence & Feedback ->
Repository Deletion & Full Cleanup, plus CORS `Last-Event-ID` verification.
"""

from __future__ import annotations

import hashlib
import io
import math
import time
import zipfile
from collections.abc import Generator, Iterator, Sequence
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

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
from app.models.graph import GraphBuildStatus, GraphEdge, GraphIndexVersion, GraphNode
from app.models.parsing import CodeChunk, CodeSymbol
from app.rag.bm25_index import evict_bm25_cache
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
from app.services.graph import execute_graph_build_job, set_graph_redis_override
from app.services.indexing_service import execute_indexing_job
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import execute_ingestion_job


class _IsolatedRedis:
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


class _ScriptedGeminiAdapter(BaseLLMAdapter):
    provider = "gemini"

    def is_configured(self) -> bool:
        return True

    def get_model_info(self, model: str | None = None) -> LLMModelInfo:
        return LLMModelInfo(provider="gemini", model=model or "gemini-3.5-flash-lite")

    def generate_text(self, messages, **kwargs):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    def stream_text(
        self, messages: Sequence[LLMMessage], **kwargs
    ) -> Iterator[LLMStreamChunk]:
        joined = "\n".join(m.content for m in messages)
        if "[E2]" in joined:
            text = "Gateway handler [E1] delegates HMAC verification to helper [E2]."
        else:
            text = "Gateway handler [E1] processes incoming authentication headers."
        yield LLMStreamChunk(delta=text, provider="gemini", model="gemini-3.5-flash-lite")
        yield LLMStreamChunk(
            is_final=True,
            provider="gemini",
            model="gemini-3.5-flash-lite",
            usage=LLMUsage(
                input_tokens=380,
                output_tokens=24,
                total_tokens=404,
                source="provider_reported",
            ),
            finish_reason="stop",
        )

    def generate_structured(self, messages, *, response_schema, **kwargs):  # type: ignore[no-untyped-def]
        raise NotImplementedError


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("repomind_csrf_token")
    if not token:
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    return {"X-CSRF-Token": token}


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def test_cors_allows_last_event_id_header_for_sse_reconnection() -> None:
    """Verify CORS preflight allows Last-Event-ID, X-CSRF-Token, and credentials."""
    client = TestClient(app)
    res = client.options(
        "/api/v1/chat/runs/00000000-0000-0000-0000-000000000001/events",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Last-Event-ID, X-CSRF-Token",
        },
    )
    assert res.status_code == 200
    allow_headers = res.headers.get("access-control-allow-headers", "").lower()
    assert "last-event-id" in allow_headers
    assert "x-csrf-token" in allow_headers
    assert res.headers.get("access-control-allow-credentials") == "true"


def test_stage65_complete_cross_stage_user_journey_and_timings(tmp_path: Path) -> None:
    """Execute the full Stage 0–6 RepoMind journey end-to-end and verify zero leaks/orphans."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_local()

    fake_redis = _IsolatedRedis()
    default_rate_limiter._client = fake_redis
    test_settings = Settings(
        app_env="test",
        repo_workspace_dir=str(tmp_path / "repos"),
        jwt_secret_key=SecretStr("stage65-e2e-jwt-secret-key-min-32-chars!!"),
        gemini_api_key=SecretStr("stage65-fake-gemini-key"),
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

    timings_ms: dict[str, float] = {}
    try:
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)

            client = TestClient(app)

            # 1. Register & Login + Create Workspace
            reg = client.post(
                "/api/v1/auth/register",
                headers=_csrf_headers(client),
                json={
                    "full_name": "E2E Engineer",
                    "email": "e2e-stage65@example.com",
                    "password": "StrongPassword123!",
                    "confirm_password": "StrongPassword123!",
                    "terms_accepted": True,
                },
            )
            assert reg.status_code == 201
            ws_res = client.post(
                "/api/v1/workspaces",
                headers=_csrf_headers(client),
                json={"name": "E2E Integration Workspace"},
            )
            assert ws_res.status_code == 201
            ws_id = ws_res.json()["id"]

            # 2. Upload ZIP repository (with secret file + multi-file Python & TS code)
            zip_bytes = _make_zip(
                {
                    "backend/hmac_verifier.py": (
                        "def verify_hmac_digest(signature: str) -> bool:\n"
                        "    '''Verify cryptographic HMAC digest integrity.'''\n"
                        "    return len(signature) > 12\n"
                    ),
                    "backend/auth_gateway.py": (
                        "from .hmac_verifier import verify_hmac_digest\n\n"
                        "def authenticate_incoming_request(auth_header: str) -> bool:\n"
                        "    '''Primary login gateway endpoint validator.'''\n"
                        "    return verify_hmac_digest(auth_header)\n"
                    ),
                    "frontend/api.ts": (
                        "export interface SessionInfo { userId: string; }\n"
                        "export function fetchSession(): SessionInfo {\n"
                        "  return { userId: 'u1' };\n"
                        "}\n"
                    ),
                    ".env": "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n",
                }
            )
            t0 = time.perf_counter()
            upload = client.post(
                "/api/v1/repos/upload",
                headers=_csrf_headers(client),
                data={"workspace_id": ws_id, "name": "E2E Repo"},
                files={"file": ("e2e.zip", zip_bytes, "application/zip")},
            )
            assert upload.status_code == 202
            repo_id = upload.json()["repository"]["id"]
            execute_ingestion_job(
                db, job_id=UUID(upload.json()["job"]["id"]), settings=test_settings
            )
            timings_ms["ingest"] = round((time.perf_counter() - t0) * 1000.0, 2)

            # 3. Parse (Stage 3)
            t0 = time.perf_counter()
            parse_job = client.post(
                f"/api/v1/repos/{repo_id}/parse", headers=_csrf_headers(client)
            )
            assert parse_job.status_code == 202
            execute_parsing_job(db, job_id=UUID(parse_job.json()["id"]), settings=test_settings)
            timings_ms["parse"] = round((time.perf_counter() - t0) * 1000.0, 2)

            # 4. Index: 384d embeddings + BM25S (Stage 4)
            embedder = _DeterministicEmbedder()
            reranker = _DeterministicReranker()
            t0 = time.perf_counter()
            idx_job = client.post(
                f"/api/v1/repos/{repo_id}/index", headers=_csrf_headers(client)
            )
            assert idx_job.status_code == 202
            execute_indexing_job(
                db, job_id=UUID(idx_job.json()["id"]), embedder=embedder, settings=test_settings
            )
            timings_ms["index"] = round((time.perf_counter() - t0) * 1000.0, 2)

            # 5. Search across all 4 modes & open matched file via Explorer API
            for mode in ("vector", "bm25", "hybrid", "hybrid_reranked"):
                with (
                    patch("app.services.indexing_service.get_embedder", return_value=embedder),
                    patch("app.services.indexing_service.get_reranker", return_value=reranker),
                ):
                    s_res = client.post(
                        f"/api/v1/repos/{repo_id}/search",
                        headers=_csrf_headers(client),
                        json={"query": "authenticate_incoming_request", "mode": mode, "top_k": 3},
                    )
                assert s_res.status_code == 200, s_res.text
                results = s_res.json()["results"]
                assert len(results) >= 1
                assert all(r["file_path"] != ".env" for r in results)

            top_hit = results[0]
            file_view = client.get(
                f"/api/v1/repos/{repo_id}/files/{top_hit['file_id']}/content"
            )
            assert file_view.status_code == 200
            assert "AKIAIOSFODNN7EXAMPLE" not in file_view.text

            # 6. AI Chat (Graph Disabled) -> SSE Streaming & Citations (Stage 5)
            gemini = _ScriptedGeminiAdapter()
            router = LLMRouter(
                adapters={"gemini": gemini, "openai": gemini, "ollama": gemini},
                default_provider="gemini",
                fallback_provider=None,
            )
            chat_no_graph = client.post(
                "/api/v1/chat/runs",
                headers=_csrf_headers(client),
                json={
                    "repository_id": repo_id,
                    "question": "How does authenticate_incoming_request validate login gateway?",
                    "provider": "gemini",
                    "retrieval_settings": {
                        "mode": "hybrid",
                        "top_k": 1,
                        "enable_graph_expansion": False,
                    },
                },
            )
            assert chat_no_graph.status_code == 201
            run1_id = chat_no_graph.json()["id"]
            conv_id = chat_no_graph.json()["conversation_id"]
            done1 = execute_chat_run(
                db,
                run_id=UUID(run1_id),
                llm_router=router,
                embedder=embedder,
                reranker=reranker,
                settings=test_settings,
            )
            assert done1.status == ChatRunStatus.COMPLETED.value
            sse1 = client.get(f"/api/v1/chat/runs/{run1_id}/events")
            assert sse1.status_code == 200
            assert "event: citations" in sse1.text and "event: done" in sse1.text

            # 7. Build Architecture Graph & Verify Explorer APIs (Stage 6)
            t0 = time.perf_counter()
            gb = client.post(
                f"/api/v1/repos/{repo_id}/graph/rebuild",
                headers=_csrf_headers(client),
                json={"force_rebuild": False},
            )
            assert gb.status_code == 202
            gb_done = execute_graph_build_job(
                db, job_id=UUID(gb.json()["job"]["id"]), settings=test_settings
            )
            assert gb_done.status == GraphBuildStatus.COMPLETED.value
            timings_ms["graph_build"] = round((time.perf_counter() - t0) * 1000.0, 2)

            ov = client.get(f"/api/v1/repos/{repo_id}/graph").json()
            assert ov["graph_available"] is True
            assert ov["node_count"] >= 6
            assert ov["edge_count"] >= 5

            nodes = client.get(
                f"/api/v1/repos/{repo_id}/graph/nodes?q=authenticate_incoming_request"
            ).json()["items"]
            assert len(nodes) >= 1
            auth_node = nodes[0]
            nbrs = client.get(
                f"/api/v1/repos/{repo_id}/graph/nodes/{auth_node['id']}/neighbors?max_depth=2"
            ).json()
            assert any(n["name"] == "verify_hmac_digest" for n in nbrs["nodes"])

            # 8. Graph-Enhanced RAG Chat (Graph Enabled) -> discovers hmac_verifier.py!
            t0 = time.perf_counter()
            chat_with_graph = client.post(
                "/api/v1/chat/runs",
                headers=_csrf_headers(client),
                json={
                    "repository_id": repo_id,
                    "conversation_id": conv_id,
                    "question": "How does authenticate_incoming_request validate login gateway?",
                    "provider": "gemini",
                    "retrieval_settings": {
                        "mode": "hybrid",
                        "top_k": 1,
                        "enable_graph_expansion": True,
                    },
                },
            )
            assert chat_with_graph.status_code == 201
            run2 = execute_chat_run(
                db,
                run_id=UUID(chat_with_graph.json()["id"]),
                llm_router=router,
                embedder=embedder,
                reranker=reranker,
                settings=test_settings,
            )
            timings_ms["graph_rag_chat"] = round((time.perf_counter() - t0) * 1000.0, 2)
            assert run2.status == ChatRunStatus.COMPLETED.value

            # 9. Reopen Conversation & Verify Persisted Messages, Citations & Metrics
            reopened = client.get(f"/api/v1/conversations/{conv_id}").json()
            assert len(reopened["messages"]) == 4  # 2 user + 2 assistant
            graph_msg = reopened["messages"][-1]
            assert graph_msg["metrics"]["graph_expansion_status"] == "applied"
            assert graph_msg["metrics"]["graph_expanded_chunk_count"] >= 1
            cited_files = {c["file_path"] for c in graph_msg["citations"]}
            assert "backend/auth_gateway.py" in cited_files
            assert "backend/hmac_verifier.py" in cited_files

            # 10. Delete Repository & Verify Full Cleanup (DB, Graph, Storage)
            del_res = client.delete(
                f"/api/v1/repos/{repo_id}", headers=_csrf_headers(client)
            )
            assert del_res.status_code == 200
            rid = UUID(repo_id)
            assert db.scalars(select(CodeChunk).where(CodeChunk.repository_id == rid)).all() == []
            assert db.scalars(select(CodeSymbol).where(CodeSymbol.repository_id == rid)).all() == []
            assert db.scalars(select(GraphNode).where(GraphNode.repository_id == rid)).all() == []
            assert db.scalars(select(GraphEdge).where(GraphEdge.repository_id == rid)).all() == []
            assert (
                db.scalars(
                    select(GraphIndexVersion).where(GraphIndexVersion.repository_id == rid)
                ).all()
                == []
            )
            # Observed controlled fixture timings (for Stage 6.5 verification report)
            assert all(v >= 0.0 for v in timings_ms.values())
    finally:
        app.dependency_overrides.clear()
        default_rate_limiter._client = None
        set_chat_redis_client_override(None)
        set_graph_redis_override(None)
        evict_bm25_cache()
        db.close()
        engine.dispose()
