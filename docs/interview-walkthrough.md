# RepoMind — Engineering Interview Walkthrough

## 1. 60-Second Project Introduction

*"RepoMind is a full-stack Codebase Intelligence Platform I built with FastAPI, Next.js, PostgreSQL 16 (`pgvector`), Redis 7, and Celery. Developers connect GitHub repositories or upload ZIP archives inside workspace-isolated projects. RepoMind scans and redacts secrets, parses Python/JavaScript/TypeScript with Tree-sitter into AST-aware chunks, indexes them in both `pgvector` (384-dim `BAAI/bge-small-en-v1.5`) and atomically versioned `bm25s`, and powers four workflows: a Hybrid Search Playground, grounded SSE AI Chat with clickable source citations, an interactive NetworkX/React Flow Architecture Graph, and Change-Impact Analysis."*

---

## 2. High-Level Architecture & Data Flow

1. **Control Plane (`FastAPI`):** Handles Argon2id/`HttpOnly`-cookie/CSRF auth, workspace RBAC, validation, and SSE streaming — never blocks HTTP workers on ML inference or Git clones.
2. **Data Plane (`PostgreSQL 16 + pgvector` + `Redis 7`):** PostgreSQL stores users, workspaces, repos, AST symbols, chunks + 384d HNSW vectors, versioned graphs, chat runs, citations, and impact reports. Redis handles rate limits, Celery queues (`default`, `indexing`, `chat`, `evals`), and ordered SSE event streams.
3. **Execution Plane (`Celery Worker`, `concurrency=1`):** Executes ingestion, secret scanning, Tree-sitter parsing, BGE embedding, atomic `bm25s` builds, NetworkX graph construction, durable chat runs, and Stage 7 impact analyses.

---

## 3. Key Design Decisions & Trade-Offs

| Decision | Why We Chose It | Trade-Off |
| :--- | :--- | :--- |
| **`pgvector` inside PostgreSQL 16** | Enforces workspace RBAC, branch/language filters, and transactions in one DB alongside vectors. | Lower raw QPS than a dedicated cluster at 100M+ vectors, but ideal for repo-scoped workloads. |
| **Single lexical engine (`bm25s`)** | Full control over code-aware tokenization (exact identifiers + camelCase/snake_case sub-tokens) without duplicating Postgres `tsvector`. | Requires atomic directory staging/publishing on persistent disk volume. |
| **Two-operation SSE chat (`POST /runs` + `GET /runs/{id}/events`)** | Decouples LLM execution into Celery + Redis Streams so browser disconnects don't abort generation and `Last-Event-ID` replays cleanly. | Slightly more moving parts than an inline FastAPI `StreamingResponse`. |
| **Pre-first-token LLM fallback only** | Prevents spliced/duplicated prose from two different models mid-stream; mid-stream failures emit a clean SSE `error` event. | Cannot transparently recover if a provider drops mid-paragraph. |
| **Configurable Cross-Encoder reranking** | Reranking improved `ky` Recall@5 (`0.542 → 0.792`), but costs ~530–600 ms on CPU and doesn't beat hybrid RRF on every repo. | Users/callers choose speed vs precision per query. |

---

## 4. Likely Senior Interviewer Questions & Technically Sound Answers

### Q1: Why combine BM25 and dense vector search with Reciprocal Rank Fusion (RRF) instead of a weighted score sum?
**Answer:** Cosine similarity (`[0, 1]`) and BM25 scores (`[0, ∞)`) live on incompatible, query-dependent scales. Naive linear combination requires brittle per-corpus normalization. RRF (`score = Σ 1 / (k + rank_i)`, `k = 60`) fuses **ranks** rather than raw scores, rewarding chunks that rank well in either or both engines without score-calibration drift.

### Q2: When does BM25 outperform dense embeddings on source code, and vice versa?
**Answer:** In our Phase 2 evaluation across `itsdangerous`, `ky`, and `flask`:
- **BM25 (`bm25s`, `0.6–1.0 ms`)** excelled on exact identifier lookups (e.g., `base64_encode`, `Recall@5 = 0.958` on `itsdangerous`) because our `code-v1` tokenizer preserves exact symbols while splitting camelCase/snake_case tokens.
- **Dense embeddings (`bge-small-en-v1.5`, 384d)** outperformed BM25 on conceptual natural-language queries (e.g., "how does Flask serialize signed cookie sessions?"), yielding +0.10 to +0.23 higher `MRR`.

### Q3: Why Tree-sitter AST parsing instead of regex or fixed-token chunking?
**Answer:** Regex breaks on multiline signatures, decorators, nested functions, and TypeScript generics; fixed-character chunking cuts functions in half and loses class/import context. Tree-sitter builds a real syntax tree with exact 1-based inclusive line/column spans, recovers gracefully from syntax errors, and lets us preserve complete functions/methods while attaching file/class/import metadata to `embedding_text`.

### Q4: How do you prevent hallucinations in citations?
**Answer:** Context assembly assigns sequential evidence IDs (`[E1]..[En]`) mapped to actual retrieved `chunk_id`s with exact file paths and 1-based line ranges. After generation, `validate_and_sanitize_citations` parses all `[Exx]` references, keeps only IDs present in `evidence_by_id`, strips fabricated IDs (e.g., `[E99]`), and stores verified `ChatCitation` rows linked to `chunk_id`.

### Q5: How do you ensure `bm25s` and `pgvector` indexes never get corrupted mid-build?
**Answer:** For `bm25s`, every build writes into a `.staging-{version}` directory with a manifest (`commit_sha`, `index_version`, `tokenizer_config`), verifies it loads cleanly, and atomically renames it into place — a failed rebuild never overwrites the active index. Similarly, `GraphIndexVersion` rows build in `BUILDING` state and flip `is_active` atomically in a single PostgreSQL transaction.

### Q6: How do you handle cycles and scalability in NetworkX graph traversal and Change-Impact Analysis?
**Answer:** Both Architecture Graph neighborhood queries and Stage 7 reverse-dependency propagation use bounded BFS (`max_depth` capped, `max_nodes` capped) with a visited set to guarantee cycle safety and bounded latency (`289–442 ms` across `itsdangerous`, `ky`, and `flask`).

### Q7: Explain your Change-Impact precision vs recall trade-off on `pallets/flask`.
**Answer:** Across all 3 real repositories, direct-file recall was `1.000`, while direct precision ranged from `0.200` to `0.500`. On `flask`, modifying `get_flashed_messages` in `src/flask/helpers.py` propagated through `src/flask/__init__.py` (a barrel re-export) into modules importing `flask` (`cli.py`, `logging.py`). In static change-impact analysis, high recall is preferred over silent false negatives, and we explicitly surface the dependency path and static-analysis disclaimer so engineers can inspect *why* a file was flagged.

### Q8: Tell me about a real bug you uncovered during testing and how you fixed it.
**Answer:** When we ran RepoMind on `sindresorhus/ky` (99 TypeScript files), indexing took 255 seconds and produced 4,959 chunks — way above expectation. Profiling showed `test/hooks.ts` (8,063 lines) emitted 937 tiny 3-line `module_header` chunks because our chunker broke uncovered module-level runs on every blank line. Coalescing uncovered lines across blank lines cut `ky` chunks by **71.2%** (4,959 → 1,429), doubled embedding speed, and boosted Vector `Recall@5` from `0.604` to `0.729`. On the same repo, we also discovered TypeScript ESM `.js` import specifiers (`../utils/normalize.js`) weren't mapping to `.ts` files; adding NodeNext `.js → .ts` resolution raised resolved `IMPORTS` 22× (21 → 464).

### Q9: How do you secure RepoMind against malicious repositories and prompt injection?
**Answer:** Four layers: (1) Zero execution of repo code (`core.hooksPath=/dev/null`, `core.symlinks=false`, Zip-Slip/symlink/ZIP-bomb checks, SSRF IP blocking); (2) Secret scanning and redaction before indexing and before LLM prompts; (3) `<code_context>` XML fencing instructing the LLM never to obey instructions inside source code/comments; (4) Strict `HttpOnly` cookie + CSRF + workspace RBAC enforcement on every API endpoint.

### Q10: Why use Celery + Redis instead of FastAPI `BackgroundTasks`?
**Answer:** FastAPI `BackgroundTasks` die on process restart, compete with HTTP event-loop memory/CPU during ML embedding, lack retry/dead-letter semantics, and don't support multi-queue isolation (`indexing` vs `chat`). Celery + Redis provides durable queuing, conservative laptop-safe worker recycling (`--concurrency=1 --max-tasks-per-child=50`), and Redis Streams for reconnectable SSE delivery.
