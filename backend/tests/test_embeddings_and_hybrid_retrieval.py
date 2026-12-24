"""Stage 4 tests: embeddings, pgvector cosine search, versioned bm25s, RRF, rerank & API."""

from __future__ import annotations

import hashlib
import io
import math
import zipfile
from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.rate_limit import default_rate_limiter
from app.main import app
from app.models.parsing import CodeChunk
from app.models.repository import (
    IndexingJob,
    JobState,
    Repository,
    RepositoryStatus,
)
from app.rag.bm25_index import (
    BM25Document,
    TokenizerConfig,
    build_and_publish_bm25_index,
    evict_bm25_cache,
    prune_retired_bm25_versions,
    search_bm25_index,
    tokenize_code_text,
)
from app.rag.embedder import (
    EmbeddingModelError,
    validate_and_normalize_vector,
)
from app.rag.reranker import rerank_candidates
from app.rag.retriever import (
    DenseSearchHit,
    FusedCandidate,
    compute_retrieval_metrics,
    deduplicate_ranked_chunks,
    reciprocal_rank_fusion,
)
from app.schemas.indexing import RetrievalFiltersRequest, RetrievalRequest
from app.services.indexing_service import execute_indexing_job, search_repository
from app.services.parsing_service import execute_parsing_job
from app.services.repository_service import TransientIngestionError, execute_ingestion_job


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

    def xread(self, streams: dict[str, str], block: int = 0, count: int = 50):
        out = []
        for stream_key, last_id in streams.items():
            entries = self._streams.get(stream_key, [])
            if last_id == "0-0":
                matched = entries[:count]
            else:
                last_seq = int(last_id.split("-")[0])
                matched = [e for e in entries if int(e[0].split("-")[0]) > last_seq][:count]
            if matched:
                out.append((stream_key, matched))
        return out


class _DeterministicHashEmbedder:
    """Fast, deterministic 384-dim semantic/token hash embedder for isolated unit tests."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        model_version: str = "v1.5",
        embedding_dim: int = 384,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.embedding_dim = embedding_dim
        self.encode_calls: int = 0
        self.encoded_texts_count: int = 0

    def _encode_one(self, text: str) -> list[float]:
        vec = np.zeros(self.embedding_dim, dtype=np.float32)
        for tok in tokenize_code_text(text):
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "little") % self.embedding_dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        if float(np.linalg.norm(vec)) == 0.0:
            vec[0] = 1.0
        return validate_and_normalize_vector(vec, expected_dim=self.embedding_dim)

    def embed_passages(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[list[float]]:
        self.encode_calls += 1
        self.encoded_texts_count += len(texts)
        out: list[list[float]] = []
        for idx, text in enumerate(texts, start=1):
            out.append(self._encode_one(text))
            if progress_callback and (idx % max(1, batch_size) == 0 or idx == len(texts)):
                progress_callback(idx, len(texts))
        return out

    def embed_query(self, query: str) -> list[float]:
        return self._encode_one(query)


class _DeterministicTokenReranker:
    model_name = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    model_version = "v2"

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        scores: list[float] = []
        for query, doc in pairs:
            q_tokens = set(tokenize_code_text(query))
            d_tokens = set(tokenize_code_text(doc))
            overlap = len(q_tokens & d_tokens)
            # Strong bonus when exact query phrase appears verbatim in doc
            exact_bonus = 3.0 if query.lower() in doc.lower() else 0.0
            scores.append(float(overlap) + exact_bonus)
        return scores


@pytest.fixture()
def stage4_env(tmp_path: Path) -> Generator[tuple[Session, Path, Settings], None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSession()

    workspace_dir = tmp_path / "repos"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    test_settings = Settings(
        app_env="test",
        database_url="sqlite+pysqlite:///:memory:",
        repo_workspace_dir=str(workspace_dir),
        hf_home=str(tmp_path / "hf_cache"),
        jwt_secret_key="stage4-test-secret-key-with-sufficient-entropy-123456",
        cookie_secure=False,
        embedding_batch_size=2,
        rate_limit_login_per_minute=100,
        rate_limit_register_per_minute=100,
    )

    fake_redis = _FakeRedis()
    default_rate_limiter._client = fake_redis
    evict_bm25_cache()

    def override_get_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    with (
        patch("app.core.config.get_settings", return_value=test_settings),
        patch("app.services.repository_service.get_settings", return_value=test_settings),
        patch("app.services.parsing_service.get_settings", return_value=test_settings),
        patch("app.services.indexing_service.get_settings", return_value=test_settings),
        patch("app.services.zip_service.get_settings", return_value=test_settings),
        patch("app.core.secret_scanner.get_settings", return_value=test_settings),
        patch("app.services.repository_service._dispatch_ingestion_task", return_value="fake-i"),
        patch("app.services.repository_service._dispatch_cleanup_task", return_value=None),
        patch("app.services.parsing_service._dispatch_parse_task", return_value="fake-p"),
        patch("app.services.indexing_service._dispatch_index_task", return_value="fake-x"),
        patch("app.services.repository_service.publish_job_event", return_value="1-0"),
        patch("app.services.parsing_service.publish_job_event", return_value="2-0"),
        patch("app.services.indexing_service.publish_job_event", return_value="3-0"),
        patch("app.services.repository_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.parsing_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.indexing_service.is_job_cancelled_in_redis", return_value=False),
        patch("app.services.repository_service.clear_job_cancel", return_value=None),
        patch("app.services.parsing_service.clear_job_cancel", return_value=None),
        patch("app.services.indexing_service.clear_job_cancel", return_value=None),
    ):
        yield db, workspace_dir, test_settings

    app.dependency_overrides.clear()
    default_rate_limiter._client = None
    evict_bm25_cache()
    db.close()
    Base.metadata.drop_all(bind=engine)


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
            "full_name": "Stage 4 Tester",
            "email": email,
            "password": "StrongPassword!123",
            "confirm_password": "StrongPassword!123",
            "terms_accepted": True,
        },
    )
    assert res.status_code == 201
    return res.json()["workspaces"][0]["id"]


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


# --- Pure Unit Tests (4A, 4C, 4D) ---


def test_embedding_validation_normalization_and_batching() -> None:
    raw = [3.0, 4.0] + [0.0] * 382
    normed = validate_and_normalize_vector(raw, expected_dim=384)
    assert len(normed) == 384
    assert math.isclose(sum(v * v for v in normed), 1.0, rel_tol=1e-5)
    assert math.isclose(normed[0], 0.6, rel_tol=1e-5)
    assert math.isclose(normed[1], 0.8, rel_tol=1e-5)

    with pytest.raises(ValueError, match="dimension mismatch"):
        validate_and_normalize_vector([0.1, 0.2], expected_dim=384)

    with pytest.raises(ValueError, match="NaN or infinite"):
        validate_and_normalize_vector([float("nan")] + [0.0] * 383, expected_dim=384)

    embedder = _DeterministicHashEmbedder()
    progress_steps: list[tuple[int, int]] = []
    vecs = embedder.embed_passages(
        ["def alpha(): pass", "def beta(): pass", "def gamma(): pass"],
        batch_size=2,
        progress_callback=lambda done, total: progress_steps.append((done, total)),
    )
    assert len(vecs) == 3
    assert all(len(v) == 384 for v in vecs)
    assert progress_steps == [(2, 3), (3, 3)]

    # Verify PostgreSQL pgvector cosine_distance (<=>) compiles cleanly on EmbeddingVector
    from sqlalchemy import select as sa_select
    from sqlalchemy.dialects import postgresql

    dist = CodeChunk.embedding.cosine_distance(vecs[0])
    compiled = str(
        sa_select(CodeChunk.id, dist.label("distance"))
        .order_by(dist.asc())
        .limit(5)
        .compile(dialect=postgresql.dialect())
    )
    assert "<=>" in compiled


def test_code_aware_tokenizer_and_bm25_atomic_versioned_publish(tmp_path: Path) -> None:
    tokens = tokenize_code_text("AuthService.rotate_refresh_token verifyAccessToken HTTPServer")
    assert "authservice" in tokens
    assert "auth" in tokens
    assert "service" in tokens
    assert "rotate_refresh_token" in tokens
    assert "rotate" in tokens
    assert "refresh" in tokens
    assert "token" in tokens
    assert "verifyaccesstoken" in tokens
    assert "verify" in tokens
    assert "access" in tokens
    assert "http" in tokens
    assert "server" in tokens

    docs = [
        BM25Document(
            chunk_id="c1",
            file_path="backend/auth.py",
            branch="main",
            language="python",
            symbol_name="rotate_refresh_token",
            text="def rotate_refresh_token(token_hash: str): revoke token family on reuse",
        ),
        BM25Document(
            chunk_id="c2",
            file_path="frontend/table.tsx",
            branch="main",
            language="typescript",
            symbol_name="BillingTable",
            text="export function BillingTable() { return <table>Invoice</table>; }",
        ),
    ]

    v1 = build_and_publish_bm25_index(
        base_dir=tmp_path,
        repository_id="repo-1",
        commit_sha="abc123",
        chunk_index_version="chk-v1",
        bm25_index_version="bm25-v1",
        documents=docs,
        tokenizer_config=TokenizerConfig(version="code-v1"),
    )
    assert v1.doc_count == 2
    assert Path(v1.index_dir).is_dir()
    assert not (tmp_path / "bm25s" / ".staging-bm25-v1").exists()

    # Exact identifier search ranks c1 #1
    outcome = search_bm25_index(
        repository_id="repo-1",
        index_version="bm25-v1",
        index_dir=v1.index_dir,
        query="rotate_refresh_token",
        top_k=5,
    )
    assert outcome.index_available is True
    assert outcome.hits[0].chunk_id == "c1"

    # Metadata language filter restricts to typescript only
    ts_only = search_bm25_index(
        repository_id="repo-1",
        index_version="bm25-v1",
        index_dir=v1.index_dir,
        query="BillingTable rotate_refresh_token",
        top_k=5,
        languages=["typescript"],
    )
    assert [h.chunk_id for h in ts_only.hits] == ["c2"]

    # Atomic publish v2 + prune retired v1
    v2 = build_and_publish_bm25_index(
        base_dir=tmp_path,
        repository_id="repo-1",
        commit_sha="def456",
        chunk_index_version="chk-v2",
        bm25_index_version="bm25-v2",
        documents=docs,
    )
    prune_retired_bm25_versions(base_dir=tmp_path, active_version=v2.index_version)
    assert Path(v2.index_dir).is_dir()
    assert not Path(v1.index_dir).exists()

    # Safe fallback when index directory is missing
    missing = search_bm25_index(
        repository_id="repo-1",
        index_version="bm25-missing",
        index_dir=tmp_path / "bm25s" / "does-not-exist",
        query="rotate_refresh_token",
    )
    assert missing.index_available is False
    assert missing.hits == []
    assert missing.fallback_reason is not None


def test_rrf_calculation_deduplication_reranking_and_metrics() -> None:
    dense = [
        DenseSearchHit(chunk_id="A", similarity=0.92, rank=1),
        DenseSearchHit(chunk_id="B", similarity=0.81, rank=2),
    ]
    lexical = [
        # B appears #1 in BM25 and #2 in dense; C appears #2 in BM25 only
        # RRF(B) = 1/62 + 1/61 > RRF(A) = 1/61
        type("Hit", (), {"chunk_id": "B", "score": 9.4, "rank": 1})(),
        type("Hit", (), {"chunk_id": "C", "score": 5.2, "rank": 2})(),
    ]
    fused = reciprocal_rank_fusion(dense, lexical, rrf_k=60, limit=5)  # type: ignore[arg-type]
    assert fused[0].chunk_id == "B"
    expected_b = (1.0 / 62.0) + (1.0 / 61.0)
    assert math.isclose(fused[0].rrf_score or 0.0, expected_b, rel_tol=1e-6)
    assert fused[1].chunk_id == "A"
    assert fused[2].chunk_id == "C"

    # Cross-Encoder reranking promotes exact match C above B
    reranker = _DeterministicTokenReranker()
    reranked = rerank_candidates(
        query="exact_billing_hook",
        candidates=fused,
        texts_by_chunk_id={
            "A": "generic helper utility",
            "B": "refresh token handler",
            "C": "def exact_billing_hook(): handle stripe webhook",
        },
        reranker=reranker,
        candidate_limit=5,
    )
    assert reranked[0].chunk_id == "C"
    assert (reranked[0].rerank_score or 0.0) > (reranked[1].rerank_score or 0.0)

    # Deduplication removes duplicate content_hash and overlapping ranges
    def _mk_chunk(chash: str, fpath: str, sline: int, eline: int):
        return type(
            "C",
            (),
            {"content_hash": chash, "file_path": fpath, "start_line": sline, "end_line": eline},
        )()

    fake_chunks = {
        "A": _mk_chunk("h1", "a.py", 1, 20),
        "A_dup": _mk_chunk("h1", "b.py", 1, 20),
        "A_sub": _mk_chunk("h2", "a.py", 2, 19),
        "B": _mk_chunk("h3", "c.py", 1, 10),
    }
    deduped = deduplicate_ranked_chunks(
        [
            FusedCandidate("A"),
            FusedCandidate("A_dup"),
            FusedCandidate("A_sub"),
            FusedCandidate("B"),
        ],
        fake_chunks,  # type: ignore[arg-type]
        limit=5,
    )
    assert [c.chunk_id for c in deduped] == ["A", "B"]

    # Deterministic IR metrics sanity check
    metrics = compute_retrieval_metrics(
        retrieved_ids=["X", "B", "Y", "A", "Z"],
        relevant_ids={"A", "B"},
        k=5,
    )
    assert metrics["recall_at_k"] == 1.0
    assert metrics["precision_at_k"] == 0.4
    assert metrics["mrr"] == 0.5
    assert 0.0 < metrics["ndcg_at_k"] < 1.0


# --- End-to-End API, Duplicate Prevention, Filtering, Versioning, RBAC & Recovery Tests ---


def test_end_to_end_stage4_indexing_dedup_search_filters_version_guard_and_rbac(
    stage4_env: tuple[Session, Path, Settings],
) -> None:
    db, _, settings = stage4_env
    owner = TestClient(app)
    viewer = TestClient(app)
    outsider = TestClient(app)

    ws_id = _register_user(owner, email="s4-owner@example.com")
    _register_user(viewer, email="s4-viewer@example.com")
    _register_user(outsider, email="s4-outsider@example.com")

    invite = owner.post(
        f"/api/v1/workspaces/{ws_id}/members",
        headers=_csrf_headers(owner),
        json={"email": "s4-viewer@example.com", "role": "viewer"},
    )
    assert invite.status_code == 201

    zip_bytes = _make_zip(
        {
            "app/auth/tokens.py": (
                "def rotate_refresh_token(session_id: str, token_hash: str) -> str:\n"
                "    '''Rotate refresh token and revoke token family on reuse detection.'''\n"
                "    return f'{session_id}:{token_hash}'\n"
            ),
            "app/billing/invoices.py": (
                "def calculate_monthly_invoice(seats: int, unit_price: float) -> float:\n"
                "    '''Compute monthly subscription billing total for workspace seats.'''\n"
                "    return round(seats * unit_price, 2)\n"
            ),
            "web/components/InvoiceCard.tsx": (
                "export function InvoiceCard({ total }: { total: number }) {\n"
                "  return <div>Monthly invoice total: {total}</div>;\n"
                "}\n"
            ),
        }
    )

    # 1. Stage 2 ingest + Stage 3 parse
    upload = owner.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(owner),
        data={"workspace_id": ws_id, "name": "Hybrid Demo"},
        files={"file": ("demo.zip", zip_bytes, "application/zip")},
    )
    assert upload.status_code == 202
    repo_id = upload.json()["repository"]["id"]
    execute_ingestion_job(db, job_id=UUID(upload.json()["job"]["id"]), settings=settings)

    parse_res = owner.post(f"/api/v1/repos/{repo_id}/parse", headers=_csrf_headers(owner))
    assert parse_res.status_code == 202
    execute_parsing_job(db, job_id=UUID(parse_res.json()["id"]), settings=settings)

    # VIEWER cannot trigger indexing (403); outsider gets 404
    assert (
        viewer.post(f"/api/v1/repos/{repo_id}/index", headers=_csrf_headers(viewer)).status_code
        == 403
    )
    assert outsider.get(f"/api/v1/repos/{repo_id}/indexing-status").status_code == 404

    # 2. First Stage 4 index build
    embedder = _DeterministicHashEmbedder()
    reranker = _DeterministicTokenReranker()

    idx_start = owner.post(
        f"/api/v1/repos/{repo_id}/index",
        headers=_csrf_headers(owner),
        json={"batch_size": 2},
    )
    assert idx_start.status_code == 202
    idx_job_id = idx_start.json()["id"]
    done_job = execute_indexing_job(
        db, job_id=UUID(idx_job_id), embedder=embedder, settings=settings
    )
    assert done_job.state == JobState.COMPLETED.value
    assert done_job.progress_pct == 100
    assert embedder.encoded_texts_count >= 3

    # Verify version tracking & ready status
    status_res = owner.get(f"/api/v1/repos/{repo_id}/indexing-status")
    assert status_res.status_code == 200
    st = status_res.json()
    assert st["repository_status"] == RepositoryStatus.READY.value
    assert st["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert st["embedding_dim"] == 384
    assert st["vector_index_version"] is not None
    assert st["bm25_index_version"] is not None
    assert st["bm25_tokenizer_config"]["version"] == "code-v1"
    assert st["reindex_required"] is False
    assert st["metadata"]["chunks_reused"] == 0
    first_bm25_version = st["bm25_index_version"]

    # 3. Duplicate embedding prevention on second index run (without force_rebuild)
    before_count = embedder.encoded_texts_count
    idx_second = owner.post(
        f"/api/v1/repos/{repo_id}/index",
        headers=_csrf_headers(owner),
        json={"force_rebuild": False},
    )
    assert idx_second.status_code == 202
    execute_indexing_job(
        db, job_id=UUID(idx_second.json()["id"]), embedder=embedder, settings=settings
    )
    assert embedder.encoded_texts_count == before_count  # Zero redundant embeddings!
    st2 = owner.get(f"/api/v1/repos/{repo_id}/indexing-status").json()
    assert st2["metadata"]["chunks_reused"] == st2["chunk_count"]
    assert st2["metadata"]["chunks_embedded"] == 0
    assert st2["bm25_index_version"] != first_bm25_version

    # 4. Search across all 4 strategies + metadata filters + viewer access + outsider 404
    with (
        patch("app.services.indexing_service.get_embedder", return_value=embedder),
        patch("app.services.indexing_service.get_reranker", return_value=reranker),
    ):
        for mode in ("vector", "bm25", "hybrid", "hybrid_reranked"):
            res = viewer.post(
                f"/api/v1/repos/{repo_id}/search",
                headers=_csrf_headers(viewer),
                json={
                    "query": "rotate_refresh_token revoke token family",
                    "mode": mode,
                    "top_k": 3,
                },
            )
            assert res.status_code == 200
            body = res.json()
            assert body["mode"] == mode
            assert body["candidate_count"] >= 1
            assert body["latency_ms"] >= 0.0
            assert body["embedding_model"] == "BAAI/bge-small-en-v1.5"
            assert body["embedding_dimensions"] == 384
            assert body["vector_index_version"]
            assert body["bm25_index_version"]
            assert len(body["results"]) >= 1
            top_hit = body["results"][0]
            assert top_hit["file_path"] == "app/auth/tokens.py"
            assert top_hit["rank"] == 1
            assert isinstance(top_hit["retrieval_sources"], list)
            if mode == "vector":
                assert top_hit["retrieval_sources"] == ["vector"]
                assert top_hit["dense_score"] is not None
            elif mode == "bm25":
                assert top_hit["retrieval_sources"] == ["bm25"]
                assert top_hit["bm25_score"] is not None
            else:
                assert "vector" in top_hit["retrieval_sources"]
                assert top_hit["rrf_score"] is not None

        # Metadata language & file_paths filters isolate TypeScript InvoiceCard
        ts_search = owner.post(
            f"/api/v1/repos/{repo_id}/search",
            headers=_csrf_headers(owner),
            json={
                "query": "monthly invoice total",
                "mode": "hybrid_reranked",
                "top_k": 5,
                "filters": {
                    "languages": ["typescript"],
                    "file_paths": ["web/components/InvoiceCard.tsx"],
                },
            },
        )
        assert ts_search.status_code == 200
        ts_results = ts_search.json()["results"]
        assert len(ts_results) == 1
        assert ts_results[0]["file_path"] == "web/components/InvoiceCard.tsx"
        assert ts_results[0]["language"] == "typescript"

        # Outsider workspace isolation
        outsider_search = outsider.post(
            f"/api/v1/repos/{repo_id}/search",
            headers=_csrf_headers(outsider),
            json={"query": "rotate_refresh_token", "mode": "bm25"},
        )
        assert outsider_search.status_code == 404

    # 5. Incompatible embedding model version guard (409 REINDEX_REQUIRED)
    mismatched_settings = settings.model_copy(
        update={"embedding_model": "other/model-768", "embedding_dim": 768}
    )
    repo_obj = db.get(Repository, UUID(repo_id))
    assert repo_obj is not None
    with pytest.raises(Exception) as exc_info:
        search_repository(
            db,
            repo_id=UUID(repo_id),
            user_id=repo_obj.created_by_user_id,  # type: ignore[arg-type]
            request=RetrievalRequest(
                query="rotate_refresh_token",
                mode="vector",
                filters=RetrievalFiltersRequest(),
            ),
            embedder=embedder,
            settings=mismatched_settings,
        )
    assert "REINDEX_REQUIRED" in str(getattr(exc_info.value, "code", exc_info.value))


def test_failed_indexing_recovery_and_celery_retry_exhaustion(
    stage4_env: tuple[Session, Path, Settings],
) -> None:
    from app.workers.tasks import index_repository_task

    db, _, settings = stage4_env
    client = TestClient(app)
    ws_id = _register_user(client, email="idx-recover@example.com")

    zip_bytes = _make_zip({"svc.py": "def compute_score(x: int) -> int:\n    return x * 2\n"})
    upload = client.post(
        "/api/v1/repos/upload",
        headers=_csrf_headers(client),
        data={"workspace_id": ws_id, "name": "Recover Repo"},
        files={"file": ("svc.zip", zip_bytes, "application/zip")},
    )
    repo_id = upload.json()["repository"]["id"]
    execute_ingestion_job(db, job_id=UUID(upload.json()["job"]["id"]), settings=settings)
    parse_res = client.post(f"/api/v1/repos/{repo_id}/parse", headers=_csrf_headers(client))
    execute_parsing_job(db, job_id=UUID(parse_res.json()["id"]), settings=settings)

    # Build a working initial index
    embedder = _DeterministicHashEmbedder()
    j1 = client.post(f"/api/v1/repos/{repo_id}/index", headers=_csrf_headers(client)).json()["id"]
    execute_indexing_job(db, job_id=UUID(j1), embedder=embedder, settings=settings)
    live_repo = db.get(Repository, UUID(repo_id))
    assert live_repo is not None
    original_bm25_version = live_repo.bm25_index_version
    assert live_repo.status == RepositoryStatus.READY.value

    # Start a force_rebuild that fails transiently in embedder -> existing working index preserved!
    j2 = client.post(
        f"/api/v1/repos/{repo_id}/index",
        headers=_csrf_headers(client),
        json={"force_rebuild": True},
    ).json()["id"]
    job_row = db.get(IndexingJob, UUID(j2))
    assert job_row is not None
    job_row.max_retries = 0
    db.commit()

    class _FailingEmbedder(_DeterministicHashEmbedder):
        def embed_passages(self, texts, *, batch_size=32, progress_callback=None):
            raise EmbeddingModelError("Simulated transient model OOM")

    with pytest.raises(TransientIngestionError):
        execute_indexing_job(
            db, job_id=UUID(j2), embedder=_FailingEmbedder(), settings=settings
        )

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
            "app.workers.tasks.execute_indexing_job",
            side_effect=TransientIngestionError("Simulated model OOM"),
        ),
        patch("app.workers.tasks.publish_job_event", return_value="1-0"),
    ):
        res = index_repository_task.run(j2)

    assert res["state"] == JobState.FAILED.value
    refreshed_job = db.get(IndexingJob, UUID(j2))
    refreshed_repo = db.get(Repository, UUID(repo_id))
    assert refreshed_job is not None and refreshed_job.error_code == "INDEX_RETRIES_EXHAUSTED"
    # Existing live working index & READY state were preserved!
    assert refreshed_repo is not None
    assert refreshed_repo.bm25_index_version == original_bm25_version
    assert refreshed_repo.status == RepositoryStatus.READY.value

    # Verify chunks remain intact in DB
    chunk_rows = list(db.query(CodeChunk).filter(CodeChunk.repository_id == UUID(repo_id)).all())
    assert len(chunk_rows) >= 1
