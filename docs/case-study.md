# RepoMind Technical Case Study — Building & Validating a Hybrid RAG and Graph-Based Codebase Intelligence Platform

## 1. Problem & Motivation

Software engineers spend more time reading unfamiliar codebases than writing new code. Naive "chat with your repo" prototypes routinely fail in production for four structural reasons:

1. **Broken Chunking:** Fixed-character splitting slices functions mid-body and strips away class/import context.
2. **Retrieval Blind Spots:** Dense vector search alone misses exact camelCase/snake_case symbol names (`normalizeRequestMethod`, `base64_encode`), while lexical search alone misses conceptual queries ("how does cookie signing expire tokens?").
3. **Unverifiable Answers:** Without strict evidence IDs and line-range mapping, LLMs hallucinate file paths or combine unrelated snippets.
4. **Zero Structural Awareness:** Flat vector stores cannot answer "what breaks if I modify `base64_encode`?" or "which tests should I run?".

**RepoMind** was engineered to solve all four problems inside a security-hardened, workspace-isolated full-stack application that runs within conservative laptop-friendly resource limits.

---

## 2. Requirements & Engineering Constraints

- **Static-Only Safety:** Never execute uploaded ZIPs or cloned GitHub repositories (`core.hooksPath=/dev/null`, `core.symlinks=false`).
- **Single Lexical Engine:** Use `bm25s` with atomic directory publishing as the sole lexical search engine rather than duplicating indexes with PostgreSQL `tsvector`.
- **Embedding & Index Consistency:** Persist `embedding_model`, `embedding_model_version`, and `embedding_dim` (`384`) with every vector index; require reindexing on model changes.
- **Durable Streaming Chat:** Execute heavy LLM runs in a Celery worker publishing ordered events to Redis Streams (`POST /chat/runs` + `GET /chat/runs/{run_id}/events`), allowing provider fallback **only before the first response token is emitted**.
- **Static Analysis Honesty:** Label every graph edge with its `resolution_method` (`ast_structural`, `static_import_resolved`, `static_imported_symbol`, `static_same_file`, `static_class_member`, `inferred_unique_symbol`) and calibrated confidence — never claiming static analysis proves runtime behavior.

---

## 3. Architecture & Technology Choices

- **PostgreSQL 16 + `pgvector` (HNSW):** Unified relational and 384-dim cosine vector store (`<=>` operator), eliminating cross-database synchronization drift between workspace RBAC, symbols, chunks, vectors, graphs, and impact reports.
- **Tree-sitter (Python, JavaScript, TypeScript/TSX):** Produces exact 1-based inclusive line/column coordinates and recovers gracefully from syntax errors without failing entire repository jobs.
- **Hybrid Retrieval (`BAAI/bge-small-en-v1.5` + `bm25s` + RRF + `cross-encoder/ms-marco-MiniLM-L-6-v2`):** Combines semantic understanding with exact identifier matching (`code-v1` tokenizer preserving raw identifiers while also splitting camelCase and snake_case sub-tokens), fused via rank-based Reciprocal Rank Fusion (`k=60`) so incompatible similarity scales never distort ranking.
- **NetworkX `MultiDiGraph` + PostgreSQL Persistence:** Allows multiple distinct edge types between the same two entities (e.g., `IMPORTS` + `CALLS`), versioned atomically in PostgreSQL and visualized interactively with React Flow.
- **Stage 7 Change-Impact Analysis:** Runs bounded reverse-dependency traversal on the active graph version from Git diffs, unified diffs, or manual symbol selections, computing deterministic 0–100 impact scores, regression test candidates, and statically discoverable API endpoints.

---

## 4. Security Architecture

- **Auth & Sessions:** Argon2id password hashing, short-lived `HttpOnly` access/refresh cookies (zero `localStorage` tokens), refresh-token rotation with reuse detection, Double-Submit CSRF (`X-CSRF-Token`), and Redis-backed rate limiting.
- **Ingestion Hardening:** Strict `https://github.com/<owner>/<repo>` validation, DNS/IP SSRF blocking, Zip-Slip path traversal/symlink/ZIP-bomb limits, and pre-index secret scanning + redaction (plaintext secrets are never persisted or sent to LLMs).
- **Prompt-Injection Defense:** Retrieved code is fenced inside `<code_context>` tags with explicit system instructions to treat repository content as untrusted data.

---

## 5. Real-World Evaluation Methodology & Tested Repositories

In Phase 2, RepoMind was evaluated against **three pinned public open-source repositories** spanning Python and TypeScript:

| Repository | License | Pinned Commit SHA | Profile | Supported / Total Files | Symbols | Chunks (Post-Fix) |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: |
| `pallets/itsdangerous` | BSD-3-Clause | `672971d66a2ef9f85151e53283113f33d642dabd` | Small Python | 15 / 50 | 144 | 141 |
| `sindresorhus/ky` | MIT | `1feef4d0774c3704a5bf1e36f3c9f4e10367b72a` | Medium TypeScript | 99 / 116 | 608 | 1,429 |
| `pallets/flask` | BSD-3-Clause | `49943b5a94413a530761350f04e896f76e8d620e` | Multi-Module Python | 83 / 236 | 1,622 | 1,611 |

- **Retrieval Dataset:** **24 manually curated, source-verified queries** (8 per repository) covering Symbol Lookup, Implementation Understanding, Dependency Understanding, Cross-File Reasoning, and Error Handling/Tests.
- **Live Infrastructure Verification:** Full live PostgreSQL 16 + `pgvector` + Redis 7 + Celery worker pipeline executed in GitHub Actions CI (`REQUIRE_LIVE_INFRA=1`, Run `51618298975`, commit `7dd9c87`) including live GitHub ingestion of `https://github.com/pallets/itsdangerous`.

---

## 6. Real-World Defects Discovered & Measurable Fixes

Testing against unfamiliar real-world repositories uncovered three genuine defects that synthetic unit tests did not catch:

1. **P2-001 (HIGH) — Module-Level Blank-Line Chunk Fragmentation (`backend/app/rag/chunker.py`):**
   - *Symptom:* `sindresorhus/ky` (99 `.ts` files) produced **4,959 chunks** (`test/hooks.ts` alone emitted 937 tiny 3-line `module_header` chunks because every blank line terminated uncovered module-level runs), taking **255.8 seconds** to embed and diluting retrieval precision.
   - *Fix:* Coalesced consecutive uncovered lines across blank lines (breaking only on covered AST symbol lines) before splitting at `MAX_CHUNK_TOKENS`.
   - *Measured Impact:* Reduced `ky` chunks **4,959 → 1,429 (-71.2%)**, cut `bge-small-en-v1.5` embedding time **255.8s → 129.5s (2× faster)**, cut vector query latency **129.7 ms → 55.4 ms**, and raised Vector `Recall@5` **0.604 → 0.729**.
2. **P2-002 (MEDIUM) — TypeScript ESM `.js` Extension Import Resolution (`backend/app/services/graph/graph_resolver.py`):**
   - *Symptom:* Modern TypeScript ESM (`NodeNext`) imports like `import { normalizeRequestMethod } from '../utils/normalize.js'` were not matching `normalize.ts` on disk, leaving `ky` with only **21** resolved `IMPORTS` edges.
   - *Fix:* Added `.js`/`.jsx`/`.mjs`/`.cjs` → `.ts`/`.tsx` fallback mapping in `_match_path_candidates`.
   - *Measured Impact:* Increased `ky` resolved `IMPORTS` **21 → 464 (22×)** and `static_imported_symbol` edges **0 → 1,623**.
3. **P2-003 (MEDIUM) — Python Package Resolution Shadowing (`backend/app/services/graph/graph_resolver.py`):**
   - *Symptom:* Unordered lookup registration allowed nested test fixture `tests/test_apps/cliapp/inner1/inner2/flask.py` to shadow `src/flask/__init__.py` for `from flask import ...`.
   - *Fix:* Sorted lookup registration to prioritize production packages (`src/`, `__init__.py`) ahead of `tests/` and `examples/`.

---

## 7. Retrieval & Change-Impact Results (Post-Fix)

### Retrieval Benchmark (24 Queries Across 3 Repositories)

| Repository (8 Queries) | Mode | Recall@5 | Precision@5 | MRR | nDCG@5 | Avg Latency |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `pallets/itsdangerous` | `vector` | 0.875 | 0.500 | 0.875 | 0.850 | 17.5 ms |
| `pallets/itsdangerous` | `bm25` | **0.958** | 0.500 | 0.754 | 0.798 | **0.6 ms** |
| `pallets/itsdangerous` | `hybrid` (RRF) | **0.958** | 0.475 | 0.906 | **0.917** | 18.1 ms |
| `pallets/itsdangerous` | `hybrid_reranked` | 0.917 | **0.575** | **0.917** | 0.887 | 533.7 ms |
| `sindresorhus/ky` | `vector` | 0.729 | 0.225 | **0.792** | **0.764** | 55.4 ms |
| `sindresorhus/ky` | `bm25` | 0.667 | 0.225 | 0.688 | 0.634 | **1.0 ms** |
| `sindresorhus/ky` | `hybrid` (RRF) | 0.542 | 0.175 | 0.625 | 0.588 | 56.4 ms |
| `sindresorhus/ky` | `hybrid_reranked` | **0.792** | **0.250** | 0.750 | 0.746 | 600.9 ms |
| `pallets/flask` | `vector` | **0.812** | 0.400 | **0.812** | **0.829** | 55.5 ms |
| `pallets/flask` | `bm25` | 0.750 | 0.400 | 0.583 | 0.616 | **1.0 ms** |
| `pallets/flask` | `hybrid` (RRF) | 0.750 | **0.450** | **0.812** | 0.741 | 56.5 ms |
| `pallets/flask` | `hybrid_reranked` | **0.812** | **0.450** | 0.750 | 0.785 | 537.0 ms |

### Change-Impact Accuracy

| Repository | Changed Symbol | Direct Recall | Direct Precision | Unrelated Files Leaked | Expected Test Recalled |
| :--- | :--- | ---: | ---: | :--- | :--- |
| `pallets/itsdangerous` | `base64_encode` | **1.000** | 0.500 | None (`[]`) | Yes (`test_encoding.py`) |
| `sindresorhus/ky` | `normalizeRequestMethod` | **1.000** | 0.500 | None (`[]`) | N/A |
| `pallets/flask` | `get_flashed_messages` | **1.000** | 0.200 | `cli.py`, `logging.py` *(barrel fan-out)* | Yes (`test_basic.py`) |

### Explicit Qualifications & Limitations

- The benchmark contains **24 manually curated queries** across three repositories; it is an informative engineering evaluation, not an exhaustive universal benchmark.
- Retrieval performance varies by repository and retrieval mode — no single retrieval mode wins universally.
- Cross-encoder reranking improves selected results (notably `ky` Recall@5 `0.542 → 0.792`) but introduces **~530–600 ms CPU overhead**, justifying its per-query toggle.
- Change-Impact direct recall was **1.000**, while direct precision ranged from **0.200 to 0.500**; static barrel re-exports (such as `src/flask/__init__.py`) can introduce false-positive impact paths.
- Live hosted Gemini generation was **not scored locally** because `GEMINI_API_KEY` was unavailable in the local evaluation environment (context assembly and `[E1]` citation validation/sanitization were verified directly).

---

## 8. Lessons Learned & Future Improvements

1. **Test on Unfamiliar Real Repos Early:** Real-world TS test suites (`ky`) and package barrels (`flask`) immediately exposed chunking and import-resolution edge cases invisible in synthetic fixtures.
2. **Symbol-Specific Barrel Filtering:** Future Stage 7 refinement can check which specific imported symbol from a barrel (`__init__.py` / `index.ts`) a downstream module actually uses, improving direct precision without sacrificing recall.
3. **Stage 8 Evaluation UI & More Languages:** Build the 10-metric RAG evaluation dashboard UI and extend Tree-sitter grammars to Java, Go, and Rust.
