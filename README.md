# RepoMind — AI-Powered Codebase Intelligence Platform

**RepoMind** is a full-stack Codebase Intelligence Platform combining **Tree-sitter AST parsing**, **Hybrid RAG (`pgvector` + versioned `bm25s` + RRF + Cross-Encoder reranking)**, **Graph-Enhanced Grounded AI Chat with verifiable source citations**, **interactive NetworkX/React Flow Architecture Graphs**, and **Stage 7 Change-Impact Analysis**.

---

## Why RepoMind?

Standard code-chat tools split files into arbitrary character chunks, miss exact symbol names during vector-only search, hallucinate file paths, and cannot explain how a change ripples across modules. RepoMind addresses these gaps with:

- **AST-Aware Code Intelligence:** Tree-sitter parses Python, JavaScript, and TypeScript/TSX into complete functions, classes, methods, interfaces, types, and imports with 1-based inclusive line coordinates.
- **Hybrid Retrieval + Reranking:** Combines dense semantic search (`BAAI/bge-small-en-v1.5`, 384-dim `pgvector` HNSW) with code-aware lexical search (`bm25s` preserving camelCase/snake_case identifiers), fused via Reciprocal Rank Fusion (`RRF`) and optionally reranked with `cross-encoder/ms-marco-MiniLM-L-6-v2`.
- **Honest Static Architecture Graphs:** Builds a versioned `networkx.MultiDiGraph` distinguishing `static_verified`, `inferred`, and `unresolved` relationships — never claiming static analysis proves runtime behavior.
- **Change-Impact Analysis:** Traces reverse dependencies from Git diffs, unified diffs, or manual symbol selections to surface affected components, regression test candidates, and statically identifiable API endpoints.
- **Security-First Design:** Treats all repository code strictly as untrusted static text (never executed), scans and redacts secrets before indexing/LLM assembly, and enforces Argon2id auth, `HttpOnly` cookies, Double-Submit CSRF, and 4-tier workspace RBAC.

---

## Feature Overview (Stages 0–7 Implemented)

| Capability | Implementation Highlights |
| :--- | :--- |
| **Auth & Workspace RBAC** | Argon2id password hashing, short-lived `HttpOnly` access/refresh cookies, refresh-token rotation & reuse detection, Double-Submit CSRF (`X-CSRF-Token`), Redis rate limiting, 4-tier RBAC (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`). |
| **Repository Ingestion & Secret Scanning** | Public/private GitHub HTTPS shallow clones (SSRF & URL validation, encrypted optional PAT via ephemeral `GIT_ASKPASS`), hardened ZIP uploads (Zip-Slip, symlink & ZIP-bomb guards), Gitleaks + regex secret scanning & pre-index redaction. |
| **AST Parsing & File Explorer** | Tree-sitter grammars for Python, JS, TS/TSX; AST-aware chunking with blank-line coalescing & controlled overlap; 3-pane File & Symbol Explorer with line-range highlighting. |
| **Hybrid Search Playground** | Side-by-side comparison of `vector`, `bm25`, `hybrid` (RRF), and `hybrid_reranked` modes with per-stage latency timings and score inspection. |
| **Grounded AI Chat & Citations** | Provider-independent LLM adapters (**Google Gemini** default, **OpenAI**, **Ollama**) with pre-first-token fallback, durable Celery `chat` worker + Redis Streams SSE (`Last-Event-ID` reconnect & cooperative cancel), `[E1]..[En]` citation validation, and optional 1-hop Architecture Graph context expansion. |
| **Architecture Graph Explorer** | Versioned `networkx.MultiDiGraph` (8 node types, 7 edge types), atomic PostgreSQL publication, interactive React Flow canvas, neighborhood expansion, and node/edge provenance inspector. |
| **Change-Impact Analysis** | Git revision diff, unified diff, and manual change inputs; bounded reverse-dependency propagation; deterministic 0–100 impact scoring; regression test & FastAPI/Express endpoint discovery. |

---

## Technology Stack

- **Frontend:** Next.js 15 (App Router), React, TypeScript (`strict: true`), Tailwind CSS, `shadcn/ui`, Framer Motion, React Flow (`@xyflow/react`), Lucide Icons.
- **Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, PostgreSQL 16 (`pgvector`), Redis 7, Celery.
- **AI, RAG & Code Analysis:** `tree-sitter` (Python, JS, TS/TSX), `sentence-transformers` (`BAAI/bge-small-en-v1.5`, 384d + `cross-encoder/ms-marco-MiniLM-L-6-v2`), `bm25s`, `networkx`, Google Gemini / OpenAI / Ollama adapters.
- **Infrastructure & CI:** Docker Compose (laptop-safe resource limits, persistent volumes), GitHub Actions CI (`pgvector/pgvector:pg16` + `redis:7-alpine` live service containers, `REQUIRE_LIVE_INFRA=1`), Playwright browser E2E.

---

## System Architecture

```mermaid
flowchart LR
    Browser["Next.js Frontend (App Router + React Flow)"] -->|"HttpOnly Cookies + X-CSRF-Token"| FastAPI["FastAPI Backend (/api/v1)"]
    FastAPI -->|"SQLAlchemy 2.0 + pgvector HNSW"| Postgres["PostgreSQL 16 + pgvector"]
    FastAPI -->|"Rate Limits + SSE Streams"| Redis["Redis 7"]
    Redis -->|"Queues: default, indexing, chat, evals"| Celery["Celery Worker (concurrency=1)"]
    Celery -->|"Tree-sitter, BGE-small, bm25s, NetworkX"| Postgres
    Celery -->|"Atomic BM25S & Sanitized Repos"| Volumes["Persistent Docker Volumes"]
    Celery -->|"Grounded Prompts (Pre-First-Token Fallback)"| LLM["Gemini / OpenAI / Ollama"]
```

### Ingestion & Hybrid Retrieval Flow

```mermaid
sequenceDiagram
    participant Dev as Developer
    participant API as FastAPI
    participant Worker as Celery Worker
    participant Store as PostgreSQL pgvector + bm25s
    participant LLM as LLM Provider

    Dev->>API: Connect GitHub Repo or Upload ZIP
    API->>Worker: Queue ingestion, secret scan, AST parse, embed, BM25S, graph
    Worker->>Store: Persist 384d vectors + atomic bm25s + versioned MultiDiGraph
    Dev->>API: POST /api/v1/chat/runs (question, mode, enable_graph_expansion)
    API-->>Dev: 202 Accepted (run_id) -> Stream GET /chat/runs/{run_id}/events
    Worker->>Store: pgvector dense + bm25s lexical -> RRF -> Optional Rerank + 1-Hop Graph
    Worker->>LLM: Stream fenced <code_context> with [E1]..[En] evidence IDs
    LLM-->>Dev: Grounded SSE tokens + validated source-line citations
```

See [docs/architecture/overview.md](docs/architecture/overview.md) for the complete ingestion, Architecture Graph (static vs. inferred), and Stage 7 Change-Impact Analysis diagrams.

---

## Screenshots

> *Note: Screenshots below are genuine Playwright captures of the compiled Next.js v1.0 production build (`1440×900` desktop and `390×844` mobile) populated via deterministic frontend E2E fixtures, as local Docker/PostgreSQL/Redis are not installed on the capture host. Full live PostgreSQL 16 + `pgvector` + Redis 7 + Celery worker integration is verified in GitHub Actions CI.*

| Landing Page | Repository Dashboard |
| :---: | :---: |
| ![RepoMind landing page with dark glassmorphism UI and 6-step RAG overview](docs/screenshots/01-landing.png) | ![RepoMind repository dashboard with workspace switcher, filters, and quick actions](docs/screenshots/02-dashboard.png) |
| **Landing Page** — Midnight-navy glassmorphism UI, live connectivity probe, and 6-step RAG pipeline explorer. | **Repository Dashboard** — Workspace-scoped repository cards with GitHub/ZIP ingestion and quick navigation. |

| File & Symbol Explorer | Hybrid Search Playground |
| :---: | :---: |
| ![RepoMind 3-pane File and Symbol Explorer with highlighted source lines](docs/screenshots/03-explorer.png) | ![RepoMind Search Playground comparing BM25S, Vector, Hybrid RRF, and Cross-Encoder modes](docs/screenshots/04-search-playground.png) |
| **File & Symbol Explorer** — Tree-sitter AST symbol outline with 1-based line-range highlighting for citations. | **Search Playground** — Compare `vector`, `bm25`, `hybrid`, and `hybrid_reranked` scores and latencies. |

| Grounded AI Chat & Citations | Interactive Architecture Graph |
| :---: | :---: |
| ![RepoMind AI Chat with SSE streaming, Use Architecture Graph toggle, and E1 citation code viewer](docs/screenshots/05-ai-chat-citations.png) | ![RepoMind React Flow Architecture Graph Explorer with node inspector](docs/screenshots/06-architecture-graph.png) |
| **AI Chat with `[E1]` Citations** — Clickable evidence badges open exact source snippets and jump straight to Explorer lines. | **Architecture Graph Explorer** — Interactive React Flow canvas backed by NetworkX with static vs. inferred edge provenance. |

| Change-Impact Analysis Dashboard | Responsive Mobile Interface (`390×844`) |
| :---: | :---: |
| ![RepoMind Stage 7 Change-Impact Analysis dashboard with dependency propagation graph and test recommendations](docs/screenshots/07-change-impact.png) | ![RepoMind mobile dashboard showing zero horizontal overflow and mobile navigation bar](docs/screenshots/08-mobile-dashboard.png) |
| **Change-Impact Analysis** — Reverse-dependency propagation canvas, deterministic impact scores, regression tests, and API endpoints. | **Responsive Mobile UI** — Clean single-column layout and sticky mobile navigation strip with zero horizontal overflow. |

---

## Real-World Benchmark Results & Limitations (Phase 2)

Evaluated against **three pinned public open-source GitHub repositories** (`pallets/itsdangerous` @ `672971d66a`, `sindresorhus/ky` @ `1feef4d077`, `pallets/flask` @ `49943b5a94`) across **24 manually curated, source-verified queries** (8 per repository spanning Symbol Lookup, Implementation, Dependency, Cross-File, and Error/Test categories) using real `BAAI/bge-small-en-v1.5` (384d), `bm25s`, and `cross-encoder/ms-marco-MiniLM-L-6-v2` models:

| Repository (8 Queries Each) | `vector` (R@5 / MRR / ms) | `bm25` (R@5 / MRR / ms) | `hybrid` (R@5 / MRR / ms) | `hybrid_reranked` (R@5 / MRR / ms) |
| :--- | :--- | :--- | :--- | :--- |
| **`pallets/itsdangerous`** (Python, 141 chunks) | 0.875 / 0.875 / 17.5 ms | **0.958** / 0.754 / **0.6 ms** | **0.958** / 0.906 / 18.1 ms | 0.917 / **0.917** / 533.7 ms |
| **`sindresorhus/ky`** (TypeScript, 1,429 chunks) | 0.729 / **0.792** / 55.4 ms | 0.667 / 0.688 / **1.0 ms** | 0.542 / 0.625 / 56.4 ms | **0.792** / 0.750 / 600.9 ms |
| **`pallets/flask`** (Python, 1,611 chunks) | **0.812** / **0.812** / 55.5 ms | 0.750 / 0.583 / **1.0 ms** | 0.750 / **0.812** / 56.5 ms | **0.812** / 0.750 / 537.0 ms |

**Important Qualifications & Limitations:**
- Retrieval performance varies by repository and query type; no single mode wins universally.
- Cross-encoder reranking improves `Recall@5` on noisy TypeScript repos (`ky`: `0.542 → 0.792`) at ~530–600 ms CPU overhead, so it is configurable per query.
- **Change-Impact Analysis:** Achieved `1.000` direct-file recall across all three repositories, with direct precision between `0.200` and `0.500`; static package barrel re-exports (e.g., `src/flask/__init__.py`) can introduce false-positive transitive paths.
- **Live LLM Evaluation:** Grounded context assembly and `[E1]` citation validation/sanitization passed on all three repos; live hosted Gemini answer faithfulness was not scored locally because `GEMINI_API_KEY` was not configured on the local evaluation host.
- **Supported AST Languages:** Python, JavaScript, and TypeScript/TSX (Java, Go, Rust remain on the roadmap).

Full methodology, defect fixes (`P2-001` `-71.2%` chunk reduction / `2×` faster embedding on `ky`, `P2-002` `22×` more resolved TS ESM imports, `P2-003` Python package priority), and per-repo breakdowns are in [docs/phase2-validation-report.md](docs/phase2-validation-report.md) and [docs/case-study.md](docs/case-study.md).

---

## Local Setup & Docker Development

### Prerequisites

- Docker Desktop / Docker Engine with Docker Compose v2 (recommended for full stack)
- Or for direct local dev: Python 3.11+, Node.js 22+, PostgreSQL 16 (`pgvector`), Redis 7

### 1. Configure Environment Variables

Copy [`.env.example`](.env.example) to `.env` and fill in safe local values (never commit `.env`):

```bash
cp .env.example .env
```

Key environment variables (all placeholders):

| Variable | Default / Example | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | `postgresql+psycopg://repomind:repomind_dev_password@db:5432/repomind` | PostgreSQL 16 + `pgvector` connection |
| `REDIS_URL` | `redis://redis:6379/0` | Rate limits, job events, chat SSE streams |
| `CELERY_BROKER_URL` | `redis://redis:6379/1` | Celery task broker |
| `JWT_SECRET_KEY` | `<32+ char random secret>` | Access/refresh token signing |
| `ENCRYPTION_KEY` | `<Fernet key>` | At-rest encryption for optional GitHub PATs |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | 384-dim dense embedding model |
| `RERANKER_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Optional Cross-Encoder reranker |
| `LLM_PROVIDER` | `gemini` (`openai` / `ollama`) | Primary server-side LLM provider |
| `GEMINI_API_KEY` | `<your_key>` | Server-side only; never exposed to frontend |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Backend API base URL for Next.js |

### 2. Start All Services with Docker Compose

```bash
docker compose up --build
```

- **Frontend:** `http://localhost:3000`
- **FastAPI Backend & OpenAPI:** `http://localhost:8000/docs`
- **PostgreSQL 16 (`pgvector`):** `localhost:5432`
- **Redis 7:** `localhost:6379`
- **Celery Worker:** consumes `default,indexing,chat,evals` queues (`--concurrency=1 --max-tasks-per-child=50`)

---

## API Overview

All mutating endpoints require valid `HttpOnly` session cookies and an `X-CSRF-Token` header:

| Domain | Representative Endpoints |
| :--- | :--- |
| **Health** | `GET /api/v1/health`, `GET /api/v1/ready` |
| **Auth & Workspaces** | `POST /api/v1/auth/{register,login,refresh,logout,logout-all}`, `GET /api/v1/auth/me`, `GET/POST /api/v1/workspaces` |
| **Repositories & Jobs** | `POST /api/v1/repos/github`, `POST /api/v1/repos/upload`, `GET/PATCH/DELETE /api/v1/repos/{id}`, `GET /api/v1/jobs/{id}/events` |
| **Parsing & Explorer** | `POST /api/v1/repos/{id}/parse`, `GET /api/v1/repos/{id}/files`, `GET /api/v1/repos/{id}/files/{file_id}/{content,symbols,chunks,imports}` |
| **Indexing & Search** | `POST /api/v1/repos/{id}/index`, `GET /api/v1/repos/{id}/indexing-status`, `POST /api/v1/repos/{id}/search` |
| **AI Chat (2-Op SSE)** | `POST /api/v1/chat/runs`, `GET /api/v1/chat/runs/{run_id}/events`, `POST /api/v1/chat/runs/{run_id}/cancel`, `GET /api/v1/conversations` |
| **Architecture Graph** | `POST /api/v1/repos/{id}/graph/rebuild`, `GET /api/v1/repos/{id}/graph`, `GET /api/v1/repos/{id}/graph/nodes/{node_id}/neighbors` |
| **Change Impact** | `POST /api/v1/repos/{id}/impact-analyses`, `GET /api/v1/repos/{id}/impact-analyses/{analysis_id}`, `GET .../items`, `GET .../tests`, `GET .../api-endpoints` |

---

## Security & Trust Boundaries

1. **Zero Code Execution:** Uploaded ZIPs and cloned GitHub repos are strictly parsed as static text (`core.hooksPath=/dev/null`, `core.symlinks=false`).
2. **Credential & Secret Hygiene:** API keys stay in server-side env vars; GitHub PATs are Fernet-encrypted at rest and never logged or passed in Git URLs/CLI args; repository secrets are redacted before indexing and LLM context assembly.
3. **Prompt-Injection Defense:** Retrieved snippets are fenced in `<code_context>` tags with explicit system instructions never to obey directives inside repository code or comments.
4. **Workspace Isolation:** Every repository, symbol, chunk, graph, chat conversation, and impact report enforces `workspace_members` RBAC on the backend.

---

## Testing & Continuous Integration

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) verifies every push to `main` with `REQUIRE_LIVE_INFRA=1` against live `pgvector/pgvector:pg16` and `redis:7-alpine` containers (latest verified green run: commit `7dd9c87`, Run `51618298975`):

```bash
# Backend lint, Alembic migration verification, and pytest suite
cd backend
./.venv/bin/ruff check .
./.venv/bin/pytest -v

# Frontend typecheck, ESLint, unit tests, production build, and Playwright E2E
cd ../frontend
npm run typecheck
npm run lint
npm test
npm run build
npm run test:e2e
```

---

## Portfolio & Engineering Documentation

- [Architecture & Pipeline Diagrams](docs/architecture/overview.md)
- [Technical Case Study](docs/case-study.md)
- [Phase 2 Real-World Validation Report](docs/phase2-validation-report.md)
- [3–5 Minute Demo Script](docs/demo-script.md)
- [Resume Bullet Variations](docs/resume-bullets.md)
- [Engineering Interview Walkthrough](docs/interview-walkthrough.md)
- [Product Specification](docs/product-specification.md) · [Database Design](docs/database-design.md) · [API Contract](docs/api-contract.md) · [RAG Design](docs/rag-design.md) · [Security Design](docs/security-design.md)

---

## Roadmap

- **Stage 8:** 10-metric RAG Evaluation Dashboard UI comparing retrieval strategies across `measured`, `sample`, and `manually_reviewed` datasets.
- **Future Languages:** Tree-sitter AST grammars for Java, Go, and Rust.
- **Production Deployment (Phase 4):** Managed PostgreSQL + `pgvector`, Redis, container orchestration, and observability (locked pending explicit project-owner approval).
