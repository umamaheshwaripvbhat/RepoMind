# RepoMind — AI-Powered Codebase Intelligence Platform

RepoMind is a full-stack Codebase Intelligence Platform built with **Advanced RAG, Hybrid Retrieval (`pgvector` + versioned `bm25s` + RRF + Cross-Encoder Reranking), Tree-sitter AST Parsing, Durable Worker-Backed SSE AI Chat, and Verified Source Citations**.

---

## Implemented Stages (0 → 6)

- **Stage 0:** Monorepo foundation, PostgreSQL 16 + `pgvector`, Redis 7, FastAPI, Celery worker, Next.js midnight-navy dark glassmorphism UI, Docker Compose with laptop-safe limits.
- **Stage 1:** Argon2id authentication, `HttpOnly` access/refresh cookies, refresh-token rotation & reuse detection, Double-Submit CSRF (`X-CSRF-Token`), Redis rate limiting, and 4-tier Workspace RBAC (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`).
- **Stage 2:** GitHub HTTPS ingestion (SSRF & URL guards, encrypted optional PAT), hardened ZIP upload (Zip-Slip, symlink & ZIP-bomb defense), Gitleaks + built-in secret scanning & redaction, and live SSE Celery job dashboard.
- **Stage 3:** Tree-sitter AST parsing (Python, JavaScript, TypeScript/TSX), AST-aware chunking with controlled overlap + deterministic text fallback, idempotent index versioning, and 3-pane File & Symbol Explorer (`/repos/[repoId]/explorer`).
- **Stage 4:** `BAAI/bge-small-en-v1.5` (384d) batch embeddings with duplicate skip, PostgreSQL `pgvector` HNSW cosine search, atomically published versioned `bm25s` (`code-v1` tokenizer), RRF hybrid retrieval, configurable `cross-encoder/ms-marco-MiniLM-L-6-v2` reranking, and Search Playground (`/repos/[repoId]/search`).
- **Stage 5:** Provider-independent LLM adapters (**Google Gemini** default, **OpenAI**, **Local Ollama**) with pre-first-token fallback, dedicated Context Assembly Engine (`[E1]..[En]` evidence mapping, token budgeting, secret redaction, prompt-injection fencing), backend citation validation, durable Celery `chat` queue + Redis Streams SSE streaming (`Last-Event-ID` replay, cancellation, retry/regenerate), conversation management, answer feedback, execution metrics, `/chat` UI with clickable citation code viewer, and `/settings/ai` provider settings.
- **Stage 6:** Versioned `networkx.MultiDiGraph` Architecture Graph (8 node types, 7 relationship types, calibrated static confidence & unresolved tracking), atomic PostgreSQL graph versioning (`0011`), async Celery `build_repository_graph_task`, bounded cycle-safe multi-hop traversal, interactive React Flow explorer (`/repos/[repoId]/architecture`), and optional **"Use Architecture Graph"** Graph-Enhanced RAG integrated into Stage 4/5 chat. See [docs/architecture-graph.md](docs/architecture-graph.md).

---

## Quick Start & Configuring Gemini

### 1. Environment Variables (`.env` at repository root)

```bash
# Primary LLM provider (default: gemini)
LLM_PROVIDER=gemini
LLM_FALLBACK_PROVIDER=ollama

# Google Gemini (obtain from Google AI Studio)
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash

# Optional alternative providers (configure only what you need)
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5-coder:7b

# Optional pricing metadata for real USD cost estimates (never hardcoded)
LLM_PRICING_JSON='{"gemini-2.5-flash":{"input_per_1m_usd":0.15,"output_per_1m_usd":0.60}}'
```

> **Security:** Keep `.env` out of Git. API keys remain strictly server-side and are never returned by any API endpoint or stored in browser storage.

### 2. Run with Docker Compose

```bash
docker compose up --build
```

Services:
- Frontend: `http://localhost:3000`
- Backend API & OpenAPI Docs: `http://localhost:8000/docs`
- PostgreSQL 16 (`pgvector`): `localhost:5432`
- Redis 7: `localhost:6379`
- Celery Worker (`default,indexing,chat,evals` queues)

### 3. Run Automated Tests & Checks

```bash
# Backend lint, unit/integration tests, and PostgreSQL migration SQL check
cd backend
./.venv/bin/ruff check .
./.venv/bin/pytest -v
./.venv/bin/alembic upgrade head --sql

# Live PostgreSQL 16 (pgvector) + Redis 7 + real Celery worker integration tests
# (requires `docker compose up -d db redis` or local Postgres 16 + Redis 7)
TEST_DATABASE_URL="postgresql+psycopg://repomind:repomind_dev_password@localhost:5432/repomind" \
TEST_REDIS_URL="redis://localhost:6379/5" \
./.venv/bin/pytest -v tests/test_stage65_live_postgres_redis_celery.py

# Optional live Gemini smoke test (requires valid GEMINI_API_KEY)
RUN_LIVE_GEMINI_TEST=1 GEMINI_API_KEY=... ./.venv/bin/pytest tests/test_stage5_chat_and_llm.py -k live

# Frontend typecheck, lint, security/workflow tests, and production build
cd ../frontend
npm run typecheck
npm run lint
npm test
npm run build
```

Continuous Integration is configured in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) using `pgvector/pgvector:pg16` and `redis:7-alpine` service containers.

---

## Architecture Documentation

- [docs/product-specification.md](docs/product-specification.md)
- [docs/system-architecture.md](docs/system-architecture.md)
- [docs/database-design.md](docs/database-design.md)
- [docs/api-contract.md](docs/api-contract.md)
- [docs/rag-design.md](docs/rag-design.md)
- [docs/architecture-graph.md](docs/architecture-graph.md)
- [docs/security-design.md](docs/security-design.md)
- [AGENTS.md](AGENTS.md)
