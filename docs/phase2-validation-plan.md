# RepoMind v1.0 — Phase 2 Real-World Repository Validation Plan

## 1. Selected Public Open-Source Repositories

All three repositories are actively maintained, permissively licensed, and evaluated strictly as static read-only source text (zero repository code execution).

| Profile | Repository | License | Branch | Pinned Commit SHA | Disk Size | Files (Supported / Total) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: |
| **Repo A (Small Python)** | `https://github.com/pallets/itsdangerous` | BSD-3-Clause | `main` | `672971d66a2ef9f85151e53283113f33d642dabd` | 275.9 KB | 15 `.py` / 50 total |
| **Repo B (Medium TypeScript)** | `https://github.com/sindresorhus/ky` | MIT | `main` | `1feef4d0774c3704a5bf1e36f3c9f4e10367b72a` | 1,365.2 KB | 99 `.ts` / 116 total |
| **Repo C (Larger Multi-Module Python)** | `https://github.com/pallets/flask` | BSD-3-Clause | `main` | `49943b5a94413a530761350f04e896f76e8d620e` | 1,745.6 KB | 83 `.py` / 236 total |

## 2. Evaluation Scope & Infrastructure Split

1. **Real-World Retrieval, Graph, and Change-Impact Quality Evaluation (Local Real Models):**
   - Uses RepoMind's actual Tree-sitter parser, AST chunker, `BAAI/bge-small-en-v1.5` (384-dim) embeddings, versioned `bm25s`, RRF, `cross-encoder/ms-marco-MiniLM-L-6-v2` reranker, NetworkX `MultiDiGraph` builder, and Stage 7 Change-Impact engine on the pinned commits above.
   - Evaluates manually verified ground-truth question sets (Categories A–E: Symbol Lookup, Implementation Understanding, Dependency Understanding, Cross-File, Error Handling & Tests) across `vector`, `bm25`, `hybrid`, and `hybrid_reranked` using exact `Recall@5`, `Precision@5`, `MRR`, and `nDCG@5`.
   - Manually audits sampled graph edges (`IMPORTS`, `EXPORTS`, `CALLS`, `INHERITS`, `CONTAINS`, `DEFINES`, `REFERENCES`) against actual source lines.
   - Evaluates Stage 7 Change-Impact accuracy (direct/affected precision, recall, test recommendation precision, unrelated exclusion, false positives/negatives) against manually verified caller/dependent ground truth.

2. **Live Infrastructure End-to-End Validation (GitHub Actions CI, `REQUIRE_LIVE_INFRA=1`):**
   - Runs against real **PostgreSQL 16 + `pgvector`**, **Redis 7**, and a live **Celery worker** process in `.github/workflows/ci.yml`.
   - Connects real public GitHub repositories via `POST /api/v1/repos/github` and executes the complete asynchronous pipeline (fetch → secret scan → Tree-sitter parse → AST chunk → pgvector HNSW + BM25S indexing → search → Architecture Graph → Change-Impact Analysis → persistence reload → cleanup).

3. **AI Chat & Citation Validation:**
   - Tests grounded context assembly, `[E1]` citation integrity, line-range verification, graph expansion, and latency. Clearly documents whether a live hosted LLM key (`GEMINI_API_KEY`) was available or whether deterministic adapter validation was used.

4. **Security & Performance Validation:**
   - Verifies HttpOnly cookies, CSRF, workspace isolation, ZIP-Slip/size limits, secret redaction, SSRF host blocking, prompt-injection fencing, and rate limiting.
   - Records cold-start vs warm-cache timings for ingestion, parsing, embedding, retrieval modes, graph construction/traversal, and change-impact analysis.
