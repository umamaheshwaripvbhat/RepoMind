# RepoMind v1.0 — Phase 2 Real-World Validation Report

**Date:** 2026-12-24  
**Scope:** Real-world validation against three pinned public open-source repositories across Python and TypeScript, using RepoMind's actual Tree-sitter parsers, AST chunker, `BAAI/bge-small-en-v1.5` (384-dim) embeddings, versioned `bm25s`, RRF, `cross-encoder/ms-marco-MiniLM-L-6-v2` reranker, NetworkX `MultiDiGraph` builder, and Stage 7 Change-Impact engine, plus live PostgreSQL 16 + `pgvector` + Redis 7 + Celery worker CI validation.

---

## Section A — Repositories Tested

All repositories were shallow-cloned read-only with Git hooks and symlinks disabled (`-c core.hooksPath=/dev/null -c core.symlinks=false`). Zero uploaded or cloned repository code was executed.

| Profile | Repository | URL | License | Branch | Pinned Commit SHA | Size | Total Files | Supported AST Files | Unsupported Files |
| :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| **Repo A (Small Python)** | `pallets/itsdangerous` | `https://github.com/pallets/itsdangerous` | BSD-3-Clause | `main` | `672971d66a2ef9f85151e53283113f33d642dabd` | 275.9 KB | 50 | 15 (`.py`) | 35 (`.rst`, `.yaml`, `.md`, etc.) |
| **Repo B (Medium TypeScript)** | `sindresorhus/ky` | `https://github.com/sindresorhus/ky` | MIT | `main` | `1feef4d0774c3704a5bf1e36f3c9f4e10367b72a` | 1,365.2 KB | 116 | 99 (`.ts`) | 17 (`.json`, `.md`, `.yml`, assets) |
| **Repo C (Larger Multi-Module Python)** | `pallets/flask` | `https://github.com/pallets/flask` | BSD-3-Clause | `main` | `49943b5a94413a530761350f04e896f76e8d620e` | 1,745.6 KB | 236 | 83 (`.py`) | 153 (`.rst`, `.html`, `.txt`, `.yaml`) |

---

## Section B — Ingestion, Parsing, Embeddings & Graph Statistics (Post-Fix)

| Metric | `pallets/itsdangerous` | `sindresorhus/ky` | `pallets/flask` |
| :--- | ---: | ---: | ---: |
| Parsed / Supported Files | 15 / 15 (0 failures) | 99 / 99 (0 failures) | 83 / 83 (0 failures) |
| Secret Scan Findings | 0 | 1 (test fixture pattern, redacted) | 3 (test fixture patterns, redacted) |
| Extracted Symbols | 144 | 608 | 1,622 |
| AST Code Chunks | 141 | 1,429 *(down from 4,959 pre-P2-001)* | 1,611 |
| Embedded Chunks (`bge-small-en-v1.5`, 384d) | 141 | 1,429 | 1,611 |
| BM25S Indexed Documents | 141 | 1,429 | 1,611 |
| Architecture Graph Nodes | 163 | 716 | 1,727 |
| Architecture Graph Edges | 723 | 6,697 *(up from 6,171 pre-P2-002)* | 5,882 |
| Unresolved Edges (Confidence < 0.5) | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) |

---

## Section C — Hybrid RAG Retrieval Quality (24 Ground-Truth Queries Across Categories A–E)

Each repository was evaluated on 8 manually curated, source-verified queries spanning Symbol Lookup (A), Implementation Understanding (B), Dependency Understanding (C), Cross-File (D), and Error Handling & Tests (E).  
**Metric conventions:** `Recall@5` = distinct relevant files retrieved in top 5 / total known relevant files; `Precision@5` = relevant chunks in top 5 / 5; `MRR` = reciprocal rank of first relevant chunk; `nDCG@5` bounded in `[0, 1]`.

### Repo A — `pallets/itsdangerous` (Python, 8 queries)

| Mode | Recall@5 | Precision@5 | MRR | nDCG@5 | Avg Latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `vector` (`bge-small-en-v1.5`, 384d) | 0.875 | 0.500 | 0.875 | 0.850 | 17.5 ms |
| `bm25` (`bm25s`, code-aware) | **0.958** | 0.500 | 0.754 | 0.798 | **0.6 ms** |
| `hybrid` (RRF `k=60`) | **0.958** | 0.475 | 0.906 | **0.917** | 18.1 ms |
| `hybrid_reranked` (CrossEncoder) | 0.917 | **0.575** | **0.917** | 0.887 | 533.7 ms |

### Repo B — `sindresorhus/ky` (TypeScript, 8 queries)

| Mode | Recall@5 | Precision@5 | MRR | nDCG@5 | Avg Latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `vector` (`bge-small-en-v1.5`, 384d) | 0.729 | 0.225 | **0.792** | **0.764** | 55.4 ms |
| `bm25` (`bm25s`, code-aware) | 0.667 | 0.225 | 0.688 | 0.634 | **1.0 ms** |
| `hybrid` (RRF `k=60`) | 0.542 | 0.175 | 0.625 | 0.588 | 56.4 ms |
| `hybrid_reranked` (CrossEncoder) | **0.792** | **0.250** | 0.750 | 0.746 | 600.9 ms |

### Repo C — `pallets/flask` (Multi-Module Python, 8 queries)

| Mode | Recall@5 | Precision@5 | MRR | nDCG@5 | Avg Latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `vector` (`bge-small-en-v1.5`, 384d) | **0.812** | 0.400 | **0.812** | **0.829** | 55.5 ms |
| `bm25` (`bm25s`, code-aware) | 0.750 | 0.400 | 0.583 | 0.616 | **1.0 ms** |
| `hybrid` (RRF `k=60`) | 0.750 | **0.450** | **0.812** | 0.741 | 56.5 ms |
| `hybrid_reranked` (CrossEncoder) | **0.812** | **0.450** | 0.750 | 0.785 | 537.0 ms |

**Key Findings:**
- `bm25s` excels on exact identifier lookups (`0.6–1.0 ms` latency; `0.958` Recall@5 on `itsdangerous`).
- Dense `bge-small-en-v1.5` outperforms BM25 on conceptual/natural-language questions (`MRR` +0.10 to +0.23 over BM25).
- Cross-encoder reranking materially boosts `Recall@5` and `Precision@5` on noisy TypeScript test-heavy repos (`ky`: `Recall@5` 0.542 → 0.792) at ~530–600 ms CPU overhead, confirming why making reranking configurable is essential.

---

## Section D — AI Chat & Citation Validation

- **Grounded Context & Citation Integrity (PASSED):** Across all 3 repositories, `assemble_chat_context` produced 5 evidence blocks per query with exact 1-based line ranges (e.g., `tests/test_itsdangerous/test_encoding.py:L17-22`, `test/network-error.ts:L80-87`, `tests/test_basic.py:L630-706`), and `validate_and_sanitize_citations` verified `[E1]` while stripping fabricated `[E99]` references (`invalid_ids: ['E99']`).
- **Live Hosted LLM Generation (PARTIALLY VERIFIED / NOT CONFIGURED LOCALLY):** `GEMINI_API_KEY` is not configured in the local macOS test environment (`gemini_api_key_configured: false`). Live hosted LLM faithfulness review against external Gemini API responses was therefore not executed locally; deterministic adapter, SSE streaming, cancellation, and citation-sanitization pipelines remain verified by the automated Stage 5 test suite.

---

## Section E — Architecture Graph Relationship Validation

| Repository | `CONTAINS` | `DEFINES` | `IMPORTS` | `EXPORTS` | `INHERITS` | `CALLS` | `REFERENCES` | Static vs Inferred |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `pallets/itsdangerous` | 162 | 144 | 144 | 38 | 18 | 165 | 52 | 100% static (`ast_structural`, `static_*`) |
| `sindresorhus/ky` | 715 | 608 | **464** *(was 21)* | 147 | 8 | 4,322 | 433 | 65.6% static / 34.4% `inferred_unique_symbol` |
| `pallets/flask` | 1,726 | 1,622 | **494** *(was 477)* | 565 | 65 | 1,195 | 215 | 86.1% static / 13.9% `inferred_unique_symbol` |

Manual source inspection of sampled edges confirmed:
- `itsdangerous`: `base64_encode -> want_bytes` (`src/itsdangerous/encoding.py:24`, `static_same_file`, `0.92`), `BadSignature -> BadData` (`src/itsdangerous/exc.py:22`, `0.95`), `src/itsdangerous/__init__.py -> encoding.py` (`0.95`).
- `ky`: `source/core/Ky.ts -> source/errors/HTTPError.ts` (`source/core/Ky.ts:1`, `static_import_resolved`, `0.95`), `HTTPError -> KyError` (`source/errors/HTTPError.ts:15`).
- `flask`: `Flask -> App` (`src/flask/app.py:108`, `static_imported_symbol`, `0.92`), `FlaskGroup -> AppGroup` (`src/flask/cli.py:531`, `0.95`).

---

## Section F — Change-Impact Accuracy Validation

| Repository | Changed Symbol | Expected Direct Files | Direct Recall | Direct Precision | Total Affected | Unrelated Leaked | Tests Recommended | Expected Test Recalled |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- | ---: | :--- |
| `pallets/itsdangerous` | `base64_encode` (`encoding.py`) | `signer.py`, `timed.py`, `url_safe.py` | **1.000** | 0.500 | 27 | **None (`[]`)** | 18 | **Yes (`test_encoding.py`)** |
| `sindresorhus/ky` | `normalizeRequestMethod` (`normalize.ts`) | `source/core/Ky.ts` | **1.000** | 0.500 | 41 | **None (`[]`)** | 0 | N/A |
| `pallets/flask` | `get_flashed_messages` (`helpers.py`) | `app.py`, `__init__.py` | **1.000** | 0.200 | 74 | `cli.py`, `logging.py` *(barrel re-export via `__init__.py`)* | 30 | **Yes (`test_basic.py`)** |

**Analysis:** Static barrel re-exports (`src/flask/__init__.py` re-exporting `get_flashed_messages` while `cli.py` and `logging.py` import `flask`) cause transitive fan-out in static analysis. This is a documented static-analysis trade-off favoring high recall (`1.000`) over silent false negatives.

---

## Section G — Security Validation

Verified via existing automated security suites (`test_auth_and_workspaces.py`, `test_repositories_and_ingestion.py`, `test_chat_and_llm.py`, `test_stage6_architecture_graph.py`, `test_stage7_change_impact_analysis.py`) and Phase 2 real-repo scanning:
- **PASSED:** Argon2id password hashing, HttpOnly cookies, CSRF token enforcement, refresh rotation + reuse detection, workspace RBAC isolation, ZIP-Slip/symlink/size-limit defense, GitHub HTTPS + SSRF host validation, secret detection & pre-LLM redaction (redacted 4 test-fixture patterns across `ky` and `flask` without storing plaintext), `<code_context>` prompt-injection fencing, and Redis rate limiting.

---

## Section H — Performance Benchmarks (Local Apple Silicon macOS, Offline HF Cache)

- **Cold model loads:** `BAAI/bge-small-en-v1.5` = `6,115.5 ms`; `cross-encoder/ms-marco-MiniLM-L-6-v2` = `265.2 ms`.
- **Per-repository warm pipeline timings:**

| Repository | Secret Scan | Parse & Chunk | BGE Embed (384d) | BM25S Build | Graph Build | Impact Analysis |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `pallets/itsdangerous` (141 chunks) | 81.3 ms | 80.0 ms | 10,263.4 ms | 43.1 ms | 230.6 ms | 289.4 ms |
| `sindresorhus/ky` (1,429 chunks) | 413.4 ms | 566.3 ms | 129,472.8 ms | 539.1 ms | 1,730.1 ms | 336.5 ms |
| `pallets/flask` (1,611 chunks) | 483.8 ms | 702.2 ms | 127,055.7 ms | 414.4 ms | 1,945.1 ms | 441.8 ms |

---

## Section I — Defects Discovered & Fixes Implemented

| ID | Severity | Stage | Root Cause | Fix & Measured Impact | Regression Test |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **P2-001** | **HIGH** | Stage 3 (`chunker.py`) | Blank lines inside uncovered module-level code terminated runs, fragmenting `ky/test/hooks.ts` into 937 tiny 3-line chunks (4,959 total). | Coalesced uncovered lines across blank lines before splitting at `MAX_CHUNK_TOKENS`. Reduced `ky` chunks **4,959 → 1,429 (-71.2%)**, cut embedding time **255.8s → 129.5s (2× faster)**, and boosted Vector `R@5` **0.604 → 0.729**. | `test_p2_001_chunker_coalesces_module_level_blocks_across_blank_lines` |
| **P2-002** | **MEDIUM** | Stage 6 (`graph_resolver.py`) | TypeScript ESM `NodeNext` imports ending in `.js` (`../utils/normalize.js`) were not mapped to `.ts`/`.tsx` files on disk. | Added `.js`/`.jsx`/`.mjs`/`.cjs` → `.ts`/`.tsx` resolution fallback in `_match_path_candidates`. Increased `ky` resolved `IMPORTS` **21 → 464 (22×)** and `static_imported_symbol` **0 → 1,623**. | `test_p2_002_graph_resolver_resolves_typescript_esm_js_extension_imports` |
| **P2-003** | **MEDIUM** | Stage 6 (`graph_resolver.py`) | Unordered `module_path_to_file` registration allowed nested `tests/` fixture files (`flask.py`) to shadow `src/flask/__init__.py`. | Sorted lookup table registration to prioritize production packages (`src/`, `__init__.py`) over `tests/`/`examples/`. | `test_p2_003_graph_resolver_prioritizes_src_package_over_test_fixture` |

---

## Section J — Automated Test & Live CI Status

- **Local Backend (`ruff` + `pytest`):** Ruff 0 errors; `pytest` **50 passed, 6 skipped** (skipped = 5 live Postgres/Redis/Celery CI tests + 1 optional Gemini smoke test).
- **Local Frontend:** `tsc --noEmit` 0 errors; `next lint` 0 warnings/errors; unit tests **6/6 passed**; Playwright browser E2E **7/7 passed**; production build succeeded.
- **Live Infrastructure CI (`.github/workflows/ci.yml`, `REQUIRE_LIVE_INFRA=1`):** Includes PostgreSQL 16 + `pgvector`, Redis 7, live Celery worker, Stage 6.5/7 live tests, AND new `test_live_phase2_public_github_repo_end_to_end` against live `https://github.com/pallets/itsdangerous`.

---

## Section K — Known Limitations & Remaining Issues

1. **Hosted LLM API Key (`GEMINI_API_KEY`) Not Present Locally:** End-to-end live Gemini answer faithfulness was not scored locally; requires setting `GEMINI_API_KEY` in environment to run the live Gemini smoke test.
2. **Barrel Re-Export Fan-Out in Static Impact Analysis:** Re-export barrels like `src/flask/__init__.py` widen transitive impact sets when downstream modules import the package root.
3. **CPU Embedding Throughput:** Embedding ~1,600 chunks on laptop CPU takes ~2 minutes with `BAAI/bge-small-en-v1.5`; mitigated by Celery background workers and chunk-hash deduplication on reindex.
4. **Supported Languages:** Tree-sitter AST parsing currently supports Python, JavaScript, and TypeScript/TSX (Java, Go, Rust remain deferred per `AGENTS.md`).

---

## Section L — Phase 2 Completion Summary

| Requirement | Status |
| :--- | :--- |
| 3 Real Public Repositories Across Python & TypeScript | **PASSED** |
| Complete Pipeline (Scan, Parse, Chunk, Embed, BM25, Graph, Impact) | **PASSED** |
| Real RAG Retrieval Metrics (`Recall@5`, `Precision@5`, `MRR`, `nDCG@5`) | **PASSED** |
| Grounded Context & Citation Validation | **PASSED** *(Live Gemini API: NOT TESTED locally — no key)* |
| Architecture Graph Manual Edge Sampling | **PASSED** |
| Change-Impact Accuracy vs Ground Truth | **PASSED** |
| Security & Performance Validation | **PASSED** |
| Critical/High Defects Fixed + Regression Tests Added | **PASSED** (`P2-001`, `P2-002`, `P2-003`) |
| Live PostgreSQL 16 / `pgvector` / Redis 7 / Celery CI | **PASSED** (`7dd9c87`, [Run 51618298975](https://github.com/umamaheshwaripvbhat/RepoMind/actions/runs/51618298975), 3m 49s) |
