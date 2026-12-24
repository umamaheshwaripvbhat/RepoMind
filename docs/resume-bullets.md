# RepoMind — Resume Bullet Variations

All metrics below are directly supported by the Phase 2 validation report ([docs/phase2-validation-report.md](phase2-validation-report.md)) and verified GitHub Actions CI runs.

---

## Variation 1 — AI / RAG Systems Engineer Focus

- Architected **RepoMind**, a full-stack Codebase Intelligence Platform (FastAPI, Next.js, PostgreSQL 16 + `pgvector`, Redis 7, Celery) combining Tree-sitter AST parsing (Python/JS/TS), `BAAI/bge-small-en-v1.5` (384d) HNSW dense retrieval, atomically versioned `bm25s` lexical search, Reciprocal Rank Fusion, and optional Cross-Encoder reranking.
- Engineered durable worker-backed SSE AI chat (Gemini/OpenAI/Ollama adapter with pre-first-token fallback, Redis Streams `Last-Event-ID` replay, `<code_context>` prompt-injection fencing, and backend `[E1]` citation validation) plus optional 1-hop NetworkX graph context expansion.
- Benchmarked retrieval and Stage 7 Change-Impact Analysis across 3 real public GitHub repositories (`pallets/itsdangerous`, `sindresorhus/ky`, `pallets/flask`; 24 curated queries); fixed module-level blank-line chunk fragmentation to cut `ky` chunks by **71.2%** (4,959 → 1,429) and embedding latency by **2×**, and added TypeScript ESM `.js` → `.ts` import resolution (**22×** more resolved imports).

---

## Variation 2 — Full-Stack / Backend Platform Engineer Focus

- Built **RepoMind**, a multi-tenant workspace-isolated codebase analysis platform using Python/FastAPI, SQLAlchemy 2.0, Alembic, PostgreSQL 16 (`pgvector`), Redis 7, Celery, and Next.js 15 / TypeScript / React Flow.
- Implemented defense-in-depth security: Argon2id password hashing, `HttpOnly` cookie sessions with refresh-token rotation and reuse detection, Double-Submit CSRF, 4-tier workspace RBAC, SSRF/Zip-Slip/ZIP-bomb guards, and pre-index secret scanning & redaction without ever executing untrusted repository code.
- Designed versioned `networkx.MultiDiGraph` persistence and Stage 7 Change-Impact Analysis (Git diff, unified diff, and manual selection) achieving **1.000** direct-file recall across 3 real open-source repos, backed by live PostgreSQL 16 / `pgvector` / Redis 7 / Celery CI pipelines in GitHub Actions and Playwright browser E2E tests.

---

## Variation 3 — Compact (2-Bullet) General Software Engineer Format

- **RepoMind — AI Codebase Intelligence Platform** *(FastAPI, Next.js, PostgreSQL/pgvector, Redis, Celery, Tree-sitter, NetworkX)*: Built an end-to-end AST-aware hybrid RAG, architecture graph, and change-impact analysis platform with durable SSE streaming, verifiable source-line citations, and Argon2id/HttpOnly/CSRF/RBAC security.
- Validated against 3 real public repositories (`itsdangerous`, `ky`, `flask`) and live PostgreSQL 16 + Redis 7 + Celery CI; resolved real-world chunk fragmentation (**-71.2%** chunks, **2×** faster BGE embedding on `ky`) and TypeScript ESM import resolution (**21 → 464** resolved imports).
