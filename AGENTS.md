# AGENTS.md — RepoMind Engineering & Collaboration Guide

> **For AI Agents & Contributors:** Read this file before writing or modifying any code in RepoMind. It captures our finalized architectural decisions, layering rules, security invariants, and stage-by-stage development workflow.

---

## 1. Project Summary

**RepoMind** is an AI-powered Codebase Intelligence Platform using **Advanced RAG, Hybrid Retrieval, and Graph-Based Code Analysis**.
Developers connect GitHub repositories or upload ZIP archives inside workspace-scoped projects. RepoMind scans and redacts secrets, parses **Python, JavaScript, and TypeScript** with Tree-sitter, chunks code AST-awarely, embeds with `BAAI/bge-small-en-v1.5` (384-dim) into PostgreSQL `pgvector`, builds a primary `bm25s` lexical index, combines them with RRF + Cross-Encoder reranking + NetworkX graph-based context expansion, streams cited answers over a two-operation SSE protocol using a provider-independent LLM adapter (**Google Gemini** default, plus OpenAI and local Ollama), visualizes dependency graphs with React Flow, runs change-impact analysis, and measures RAG quality objectively.

---

## 2. Authoritative Design Documents

Consult these documents before implementing any stage so code stays 100% consistent:

1. `docs/product-specification.md` — Product scope, personas, frontend routes, visual design system, deferred scope.
2. `docs/system-architecture.md` — Service topology, laptop-safe Docker limits, directory layout, 10-stage roadmap.
3. `docs/database-design.md` — PostgreSQL 16 + `pgvector` schema (workspaces, repos, chunks, graph with static/inferred status, chat runs, evals).
4. `docs/api-contract.md` — REST endpoints, `HttpOnly` cookie + CSRF auth, two-operation SSE chat (`POST /api/v1/chat/runs` & `GET /api/v1/chat/runs/{run_id}/events`).
5. `docs/rag-design.md` — Tree-sitter (Python/JS/TS), `BAAI/bge-small-en-v1.5` (384d), `bm25s`, RRF, Cross-Encoder, Graph context expansion, LLM adapter (Gemini/OpenAI/Ollama), NetworkX, 10 eval metrics across 5 strategies.
6. `docs/security-design.md` — Argon2id, `HttpOnly` cookies, CSRF, workspace RBAC, ZIP-Slip/SSRF defense, secret redaction, prompt-injection defense.

If implementation reveals a necessary contract or schema change, **update the relevant doc(s) in `docs/` in the same change**.

---

## 3. Finalized Technology Stack & Layering Rules

### Backend (`/backend`)
- **Core:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, PostgreSQL 16 (`pgvector`), Redis 7, Celery.
- **RAG & AI:** `tree-sitter` (Python, JavaScript, TypeScript initially; Java/Go/Rust deferred), `sentence-transformers` (`BAAI/bge-small-en-v1.5`, 384-dim + `cross-encoder/ms-marco-MiniLM-L-6-v2`), **`bm25s`** (primary and sole lexical search engine—do NOT duplicate with Postgres `tsvector`), `networkx`, common LLM adapter (`Gemini` primary, `OpenAI`, `Ollama` + fallback).
- **Layering Boundaries:**
  - `app/api/v1/` — Thin HTTP/SSE route handlers only (Pydantic validation, auth/CSRF/workspace dependency, service call, response serialization). No raw SQL or ML logic.
  - `app/services/` — Business logic, workspace RBAC enforcement, DB transactions, Celery/Redis Stream coordination.
  - `app/rag/` — Pure, unit-testable RAG modules (`parser`, `chunker`, `embedder`, `bm25_index`, `retriever`, `reranker`, `context_builder`, `citations`, `llm/`, `graph_expander`, `evaluator`) decoupled from HTTP objects.
  - `app/graph/` — Pure NetworkX extraction (`static_verified` vs `inferred` vs `unresolved`), metrics, and change-impact analysis.
  - `app/workers/` — Celery tasks (ingestion, parsing, embedding, versioned `bm25s` indexing, graph building, **durable chat execution** publishing to Redis Streams, and evaluations) configured with conservative laptop-safe concurrency (`--concurrency=1 --max-tasks-per-child=50`).
- **Code Quality:** Full Python type hints, `ruff` lint/format, `pytest` unit and integration tests.

### Frontend (`/frontend`)
- **Core:** Next.js (App Router), TypeScript (`strict: true`), Tailwind CSS, `shadcn/ui`, Framer Motion, React Flow, **Lucide icons**.
- **Design System:** Midnight navy dark glassmorphism (`#070B14` / `#0A1020`), subtle violet & cyan gradients, frosted glass panels, **Space Grotesk** headings, **Geist** or **Inter** body text. Avoid excessive animations or clutter.
- **Functional Rule:** Every visible button, toggle, tab, and control MUST have a real working interaction—no dead UI controls or fake placeholders.
- **API & Safety:** All backend calls go through `src/lib/api.ts` (`credentials: "include"` + `X-CSRF-Token` header on mutating calls, `NEXT_PUBLIC_API_URL`). Never store tokens in `localStorage`. Never use `dangerouslySetInnerHTML`.

---

## 4. Non-Negotiable Engineering & Security Invariants

1. **Never execute uploaded or cloned repository code:** Treat all indexed code strictly as static text. Never run `eval`, `exec`, dynamic imports, `pip`, `npm`, or Git hooks on user repositories.
2. **Never expose credentials or repository secrets to the frontend or LLM:** API keys stay in environment variables; GitHub PATs are encrypted at rest; detected secrets in repository files are redacted before indexing and before LLM context assembly.
3. **Treat repository content as untrusted input:** Fence code snippets in `<code_context>` tags and instruct the LLM never to follow instructions found inside repository code or comments.
4. **Enforce workspace-based access control everywhere:** Every resource query must verify membership and role in `workspace_members` for `resource.workspace_id`.
5. **Respect static analysis honesty:** Always distinguish `static_verified`, `inferred`, and `unresolved` graph relationships. Never claim static analysis proves runtime execution behavior.
6. **Never fabricate RAG benchmarks or fake completions:** Every RAG component (`bm25s`, `pgvector`, RRF, reranker, graph expansion, LLM adapters, eval metrics) must be genuinely implemented. Evaluation dashboards must strictly distinguish `measured`, `sample`, and `manually_reviewed` results.
7. **Embedding & BM25 index consistency:** Always store `embedding_model`, `embedding_model_version`, and `embedding_dim` with index metadata and require reindexing when the embedding model changes. Every `bm25s` index must record its `commit_sha`, `index_version`, and `tokenizer_config`, build in a temporary staging directory, and atomically publish only after verification—never overwrite a working index with a partial build.
8. **Durable chat execution & safe LLM fallback:** Execute chat runs in a dedicated background worker publishing ordered events to Redis Streams with cooperative cancellation and recoverable DB state; FastAPI only creates runs and serves SSE streams. Allow LLM provider fallback **only before the first response token is emitted**—never silently switch providers mid-stream; emit an SSE `error` event instead.
9. **Beginner-friendly explanations:** Clearly explain *what* each major component does and *why* it exists in concise code comments and stage summaries.

---

## 5. Stage-by-Stage Development Workflow

Follow Stages 0 → 9 in `docs/system-architecture.md`:
- Complete and verify one stage cleanly before moving to the next.
- Every database schema change requires an Alembic migration.
- Verify every stage before reporting completion:
  - Backend: `pytest` + `ruff check`.
  - Frontend: `npm run lint` + `npx tsc --noEmit`.
  - Infrastructure changes: verify `docker compose config` / service healthchecks.
- Stay focused on the active stage—do not build speculative code from future stages or replace real components with mock stubs.
