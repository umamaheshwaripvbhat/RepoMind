"""Reproducible Stage 4 Retrieval Benchmark (REAL BGE-small + bm25s + RRF + Cross-Encoder).

Run directly with:
    ./.venv/bin/python tests/benchmark_stage4_retrieval.py

Never fabricates numbers: builds a real multi-file Python/TypeScript fixture repository,
parses with Tree-sitter, chunks AST-awarely, embeds with BAAI/bge-small-en-v1.5 (384d),
indexes with code-aware bm25s, and measures Recall@5, Precision@5, MRR, nDCG@5, and
mean latency across vector, bm25, hybrid, and hybrid_rerank.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.parsing import CodeChunk
from app.rag.bm25_index import (
    BM25Document,
    TokenizerConfig,
    build_and_publish_bm25_index,
    search_bm25_index,
)
from app.rag.chunker import generate_code_chunks
from app.rag.embedder import SentenceTransformerEmbedder, compute_embedding_text_hash
from app.rag.parser import parse_source_file
from app.rag.reranker import CrossEncoderReranker, rerank_candidates
from app.rag.retriever import (
    FusedCandidate,
    compute_retrieval_metrics,
    deduplicate_ranked_chunks,
    reciprocal_rank_fusion,
    search_dense_vectors,
)

BENCHMARK_FILES: dict[str, tuple[str, str]] = {
    "backend/auth/session.py": (
        "python",
        '''"""Authentication session rotation and replay protection."""
import hashlib
import secrets

def hash_refresh_token(raw_token: str) -> str:
    """Hash opaque refresh token before storing in PostgreSQL."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

def rotate_refresh_token(session_store: dict, raw_token: str) -> dict:
    """Rotate refresh token and revoke entire token family if reuse is detected."""
    token_hash = hash_refresh_token(raw_token)
    record = session_store.get(token_hash)
    if record is None or record.get("revoked"):
        revoke_token_family(session_store, record["family_id"] if record else "unknown")
        raise PermissionError("ERR_REFRESH_TOKEN_REUSE")
    record["revoked"] = True
    new_token = secrets.token_urlsafe(32)
    session_store[hash_refresh_token(new_token)] = {
        "family_id": record["family_id"],
        "revoked": False,
    }
    return {"refresh_token": new_token, "family_id": record["family_id"]}

def revoke_token_family(session_store: dict, family_id: str) -> int:
    """Revoke every active refresh session belonging to a compromised token family."""
    revoked_count = 0
    for rec in session_store.values():
        if rec.get("family_id") == family_id:
            rec["revoked"] = True
            revoked_count += 1
    return revoked_count
''',
    ),
    "backend/security/csrf.py": (
        "python",
        '''"""Double-Submit Cookie CSRF validation middleware."""
import hmac

CSRF_COOKIE_NAME = "repomind_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"

def verify_csrf_double_submit(cookie_token: str | None, header_token: str | None) -> bool:
    """Verify state-changing requests carry matching CSRF cookie and header tokens."""
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)
''',
    ),
    "backend/security/zip_guard.py": (
        "python",
        '''"""Hardened ZIP archive extraction defending against Zip-Slip and ZIP bombs."""
from pathlib import Path

MAX_COMPRESSION_RATIO = 100.0

def validate_zip_member_path(dest_root: Path, member_name: str) -> Path:
    """Block path traversal (../) and absolute paths inside uploaded ZIP files."""
    resolved_root = dest_root.resolve()
    target = (resolved_root / member_name).resolve()
    if not target.is_relative_to(resolved_root):
        raise ValueError("ERR_ZIP_SLIP_DETECTED")
    return target

def check_zip_bomb_ratio(compressed_bytes: int, uncompressed_bytes: int) -> None:
    """Reject archives whose expansion ratio exceeds safe limits."""
    ratio = uncompressed_bytes / max(1, compressed_bytes)
    if ratio > MAX_COMPRESSION_RATIO:
        raise ValueError("ERR_ZIP_BOMB_RATIO")
''',
    ),
    "backend/security/ssrf.py": (
        "python",
        '''"""GitHub HTTPS URL validation and SSRF private-IP blocking."""
import ipaddress
from urllib.parse import urlparse

def validate_github_https_url(raw_url: str) -> str:
    """Allow only public github.com HTTPS repository URLs and reject private networks."""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise ValueError("ERR_INVALID_GITHUB_HOST")
    if parsed.username or parsed.password:
        raise ValueError("ERR_EMBEDDED_CREDENTIALS_FORBIDDEN")
    return f"https://github.com{parsed.path.rstrip('/')}"

def assert_public_ip_address(ip_text: str) -> None:
    """Block loopback, link-local, metadata, and RFC1918 internal IP targets."""
    addr = ipaddress.ip_address(ip_text)
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        raise ValueError("ERR_SSRF_PRIVATE_IP_BLOCKED")
''',
    ),
    "backend/rag/chunking.py": (
        "python",
        '''"""AST-aware code chunk splitting with line overlap."""

def split_oversized_function(lines: list[str], max_lines: int = 80, overlap: int = 10) -> list[str]:
    """Split extremely large functions across overlapping line windows without empty chunks."""
    chunks: list[str] = []
    idx = 0
    while idx < len(lines):
        window = lines[idx : idx + max_lines]
        snippet = "\\n".join(window).strip()
        if snippet:
            chunks.append(snippet)
        if idx + max_lines >= len(lines):
            break
        idx = max(idx + 1, idx + max_lines - overlap)
    return chunks
''',
    ),
    "backend/rag/bm25_publish.py": (
        "python",
        '''"""Atomic BM25S staging and manifest publication."""
from pathlib import Path

def publish_staged_bm25_directory(staging_dir: Path, live_dir: Path) -> Path:
    """Atomically swap a verified staging BM25 index into the active version path."""
    if not (staging_dir / "manifest.json").is_file():
        raise RuntimeError("Missing BM25 manifest before atomic publish")
    staging_dir.rename(live_dir)
    return live_dir
''',
    ),
    "backend/workers/rate_limiter.py": (
        "python",
        '''"""Redis sliding-window rate limiter for auth endpoints."""

def check_login_rate_limit(redis_client, ip_address: str, max_per_minute: int = 10) -> bool:
    """Increment per-IP login counter and deny brute-force attempts exceeding threshold."""
    key = f"ratelimit:login:{ip_address}"
    current = int(redis_client.incr(key))
    if current == 1:
        redis_client.expire(key, 60)
    return current <= max_per_minute
''',
    ),
    "backend/billing/usage.py": (
        "python",
        '''"""LLM token consumption and USD cost estimation per query."""

def estimate_query_cost_usd(prompt_tokens: int, completion_tokens: int, model: str) -> float:
    """Calculate estimated dollar cost from prompt and completion token counts."""
    rates = {
        "gemini-3.5-flash-lite": (0.00030, 0.00250),
        "gpt-4o-mini": (0.00015, 0.00060),
        "ollama": (0.0, 0.0),
    }
    in_rate, out_rate = rates.get(model, (0.0, 0.0))
    return round((prompt_tokens / 1000.0) * in_rate + (completion_tokens / 1000.0) * out_rate, 6)
''',
    ),
    "frontend/src/lib/sseClient.ts": (
        "typescript",
        '''/** Reconnectable Server-Sent Events client using Last-Event-ID. */
export interface ProgressEvent {
  event_id: string;
  sequence: number;
  state: string;
  progress_pct: number;
}

export function subscribeProgressStream(
  jobId: string,
  onEvent: (evt: ProgressEvent) => void
): () => void {
  const source = new EventSource(`/api/v1/jobs/${jobId}/events`, {
    withCredentials: true,
  });
  let lastSequence = -1;
  source.addEventListener("progress", (ev: MessageEvent) => {
    const parsed = JSON.parse(ev.data) as ProgressEvent;
    if (parsed.sequence <= lastSequence) return;
    lastSequence = parsed.sequence;
    onEvent(parsed);
  });
  return () => source.close();
}
''',
    ),
    "frontend/src/components/WorkspaceSwitcher.tsx": (
        "typescript",
        '''/** Workspace dropdown switcher respecting RBAC roles. */
export interface WorkspaceOption {
  id: string;
  name: string;
  role: "owner" | "admin" | "member" | "viewer";
}

export function selectActiveWorkspace(
  workspaces: WorkspaceOption[],
  preferredId: string | null
): WorkspaceOption | null {
  if (preferredId) {
    const found = workspaces.find((w) => w.id === preferredId);
    if (found) return found;
  }
  return workspaces[0] ?? null;
}
''',
    ),
}

BENCHMARK_QUERIES: list[dict[str, object]] = [
    {
        "query": "how does refresh token rotation detect replay attacks and revoke sessions?",
        "expected_targets": {"backend/auth/session.py::rotate_refresh_token"},
    },
    {
        "query": "ERR_REFRESH_TOKEN_REUSE",
        "expected_targets": {"backend/auth/session.py::rotate_refresh_token"},
    },
    {
        "query": "verify_csrf_double_submit",
        "expected_targets": {"backend/security/csrf.py::verify_csrf_double_submit"},
    },
    {
        "query": "how do we prevent path traversal when extracting uploaded zip files?",
        "expected_targets": {"backend/security/zip_guard.py::validate_zip_member_path"},
    },
    {
        "query": "ERR_ZIP_BOMB_RATIO",
        "expected_targets": {"backend/security/zip_guard.py::check_zip_bomb_ratio"},
    },
    {
        "query": "block private internal IP addresses and SSRF in repository URLs",
        "expected_targets": {"backend/security/ssrf.py::assert_public_ip_address"},
    },
    {
        "query": "split_oversized_function overlapping line windows",
        "expected_targets": {"backend/rag/chunking.py::split_oversized_function"},
    },
    {
        "query": (
            "how is a newly built bm25 index published atomically without overwriting live data?"
        ),
        "expected_targets": {"backend/rag/bm25_publish.py::publish_staged_bm25_directory"},
    },
    {
        "query": "deduplicate reconnected SSE progress stream events by sequence number",
        "expected_targets": {"frontend/src/lib/sseClient.ts::subscribeProgressStream"},
    },
    {
        "query": "estimate_query_cost_usd prompt_tokens completion_tokens",
        "expected_targets": {"backend/billing/usage.py::estimate_query_cost_usd"},
    },
]


def run_benchmark() -> dict[str, object]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = SessionMaker()

    repo_id = uuid4()
    ws_id = uuid4()
    chunk_version = "bench-v1"

    cache_dir = str(Path.home() / ".cache" / "huggingface")
    embedder = SentenceTransformerEmbedder(
        model_name="BAAI/bge-small-en-v1.5",
        model_version="v1.5",
        embedding_dim=384,
        cache_dir=cache_dir,
    )
    reranker = CrossEncoderReranker(
        model_name="cross-encoder/ms-marco-MiniLM-L-6-v2",
        model_version="v2",
        cache_dir=cache_dir,
    )

    # 1. Parse & AST-chunk every fixture file
    chunk_rows: list[CodeChunk] = []
    for file_path, (language, src) in BENCHMARK_FILES.items():
        parsed = parse_source_file(file_path=file_path, source_text=src, language=language)
        generated = generate_code_chunks(parsed=parsed, source_text=src, branch="main")
        file_id = uuid4()
        for ch in generated:
            chunk_rows.append(
                CodeChunk(
                    id=uuid4(),
                    workspace_id=ws_id,
                    repository_id=repo_id,
                    file_id=file_id,
                    symbol_id=None,
                    symbol_ids=[],
                    index_version=chunk_version,
                    file_path=file_path,
                    branch="main",
                    language=parsed.language,
                    chunk_type=ch.chunk_type,
                    chunk_index=ch.chunk_index,
                    symbol_name=ch.symbol_name,
                    parent_symbol=ch.parent_symbol,
                    start_line=ch.start_line,
                    end_line=ch.end_line,
                    content=ch.content,
                    embedding_text=ch.embedding_text,
                    content_hash=ch.content_hash,
                    token_count=ch.token_count,
                    contains_redacted_secrets=False,
                    metadata_json=ch.metadata,
                )
            )

    # 2. Real BAAI/bge-small-en-v1.5 embeddings
    t_emb = time.perf_counter()
    vectors = embedder.embed_passages([c.embedding_text for c in chunk_rows], batch_size=16)
    embed_index_ms = round((time.perf_counter() - t_emb) * 1000.0, 2)

    for ch, vec in zip(chunk_rows, vectors, strict=True):
        ch.embedding = vec
        ch.embedding_text_hash = compute_embedding_text_hash(ch.embedding_text)
        ch.embedding_model = embedder.model_name
        ch.embedding_model_version = embedder.model_version
        ch.embedding_dim = embedder.embedding_dim
        ch.vector_index_version = "vec-bench-1"
        db.add(ch)
    db.commit()

    chunks_by_id = {str(ch.id): ch for ch in chunk_rows}
    texts_by_id = {str(ch.id): ch.embedding_text for ch in chunk_rows}

    with tempfile.TemporaryDirectory() as tmp:
        bm25_pub = build_and_publish_bm25_index(
            base_dir=Path(tmp),
            repository_id=str(repo_id),
            commit_sha="bench-sha",
            chunk_index_version=chunk_version,
            bm25_index_version="bm25-bench-1",
            documents=[
                BM25Document(
                    chunk_id=str(ch.id),
                    file_path=ch.file_path,
                    branch=ch.branch,
                    language=ch.language,
                    symbol_name=ch.symbol_name,
                    text=ch.embedding_text,
                )
                for ch in chunk_rows
            ],
            tokenizer_config=TokenizerConfig(version="code-v1"),
        )

        # Warm models once before measuring online retrieval latency
        _ = embedder.embed_query("warmup")
        _ = reranker.score_pairs([("warmup", "def warmup(): pass")])

        summary: dict[str, dict[str, float]] = {}
        for strategy in ("vector", "bm25", "hybrid", "hybrid_rerank"):
            recalls, precisions, mrrs, ndcgs, latencies = [], [], [], [], []
            for case in BENCHMARK_QUERIES:
                q = str(case["query"])
                expected_targets: set[str] = set(case["expected_targets"])  # type: ignore[arg-type]

                t0 = time.perf_counter()
                dense_hits = []
                bm25_hits = []
                if strategy in ("vector", "hybrid", "hybrid_rerank"):
                    q_vec = embedder.embed_query(q)
                    dense_hits = search_dense_vectors(
                        db,
                        repository_id=repo_id,
                        workspace_id=ws_id,
                        chunk_index_version=chunk_version,
                        embedding_model=embedder.model_name,
                        embedding_model_version=embedder.model_version,
                        embedding_dim=embedder.embedding_dim,
                        query_vector=q_vec,
                        top_k=20,
                    )
                if strategy in ("bm25", "hybrid", "hybrid_rerank"):
                    bm25_hits = search_bm25_index(
                        repository_id=str(repo_id),
                        index_version=bm25_pub.index_version,
                        index_dir=bm25_pub.index_dir,
                        query=q,
                        top_k=20,
                    ).hits

                if strategy == "vector":
                    cands = [
                        FusedCandidate(h.chunk_id, vector_score=h.similarity, vector_rank=h.rank)
                        for h in dense_hits
                    ]
                elif strategy == "bm25":
                    cands = [
                        FusedCandidate(h.chunk_id, bm25_score=h.score, bm25_rank=h.rank)
                        for h in bm25_hits
                    ]
                else:
                    cands = reciprocal_rank_fusion(dense_hits, bm25_hits, rrf_k=60, limit=15)
                    if strategy == "hybrid_rerank":
                        cands = rerank_candidates(
                            query=q,
                            candidates=cands,
                            texts_by_chunk_id=texts_by_id,
                            reranker=reranker,
                            candidate_limit=15,
                        )

                final = deduplicate_ranked_chunks(cands, chunks_by_id, limit=5)
                latency_ms = (time.perf_counter() - t0) * 1000.0

                retrieved_targets = [
                    f"{chunks_by_id[c.chunk_id].file_path}::"
                    f"{chunks_by_id[c.chunk_id].symbol_name or chunks_by_id[c.chunk_id].chunk_type}"
                    for c in final
                ]
                m = compute_retrieval_metrics(
                    retrieved_ids=retrieved_targets,
                    relevant_ids=expected_targets,
                    k=5,
                )
                recalls.append(m["recall_at_k"])
                precisions.append(m["precision_at_k"])
                mrrs.append(m["mrr"])
                ndcgs.append(m["ndcg_at_k"])
                latencies.append(latency_ms)

            n = len(BENCHMARK_QUERIES)
            summary[strategy] = {
                "recall_at_5": round(sum(recalls) / n, 4),
                "precision_at_5": round(sum(precisions) / n, 4),
                "mrr": round(sum(mrrs) / n, 4),
                "ndcg_at_5": round(sum(ndcgs) / n, 4),
                "avg_latency_ms": round(sum(latencies) / n, 2),
            }

    db.close()
    return {
        "result_origin": "measured",
        "embedding_model": embedder.model_name,
        "embedding_dim": embedder.embedding_dim,
        "reranker_model": reranker.model_name,
        "files_indexed": len(BENCHMARK_FILES),
        "chunks_indexed": len(chunk_rows),
        "queries_evaluated": len(BENCHMARK_QUERIES),
        "index_embed_ms": embed_index_ms,
        "strategies": summary,
    }


if __name__ == "__main__":
    report = run_benchmark()
    print(json.dumps(report, indent=2))
