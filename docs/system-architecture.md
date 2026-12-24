# RepoMind — System Architecture

> **Purpose of this Document:** Explains *how* every part of RepoMind works together, *why* each technology was chosen in simple language, how data moves through the platform, and the 10-stage plan for building it.

---

## 1. High-Level Architecture Overview

RepoMind uses a **decoupled web + background worker architecture**.

Why separate the API server from the background worker? Indexing a codebase—cloning Git repositories, parsing files with Tree-sitter, running neural embedding models, building a `bm25s` index, and computing a NetworkX graph—takes seconds to minutes. Running those inside a web request would freeze the UI and time out. Instead:
- **FastAPI** handles fast user requests, retrieval, graph queries, creates durable chat runs, and streams SSE events from Redis Streams.
- **Redis 7** acts as the **Celery job broker**, the **SSE event stream buffer** (enabling chat reconnection and cooperative cancellation), and rate-limit store.
- **Celery workers** perform all heavy indexing, evaluation, and **durable chat execution** asynchronously with conservative resource limits, publishing execution events to Redis Streams and persisting run state in PostgreSQL.
- **PostgreSQL 16 + `pgvector`** stores all relational data, workspace permissions, graph tables, chat runs, evaluations, and 384-dim dense embeddings in one ACID-compliant database.

```mermaid
flowchart TB
    User["Developer Browser"]

    subgraph Frontend["Frontend Service (Next.js App Router + TypeScript)"]
        UI["Dark Glassmorphism UI\n(Tailwind + shadcn/ui + Lucide + Framer Motion)"]
        GraphUI["React Flow\nArchitecture & Impact Graph"]
        ChatUI["Resilient SSE Chat & Code Viewer\n(Reconnect + Cancel + Citations)"]
    end

    subgraph Backend["API Service (Python + FastAPI)"]
        Auth["Auth & Workspace RBAC\n(Argon2 + HttpOnly Cookies + CSRF)"]
        API["REST & SSE Routers (/api/v1)"]
        RAGQuery["Online RAG Engine\n(pgvector + bm25s + RRF + Reranker + Graph Expansion)"]
        LLMAdapter["Provider-Independent LLM Adapter\n(Gemini Default | OpenAI | Ollama + Fallback)"]
        GraphSvc["Graph & Impact Service\n(NetworkX Traversal)"]
    end

    subgraph Async["Background Processing & Event Bus"]
        Redis[("Redis 7\nCelery Broker · SSE Run Streams\nCancel Flags · Rate Limits")]
        Worker["Celery Worker (Conservative Concurrency)\nGit/ZIP · Secret Scan · Tree-sitter\nEmbeddings · Versioned bm25s · NetworkX\nDurable Chat Execution · Evals"]
    end

    subgraph Storage["Persistence Layer"]
        PG[("PostgreSQL 16 + pgvector\nWorkspaces · Users · Repos · Files · Chunks\nVectors (384-dim HNSW) · Graph · Chat Runs · Evals")]
        FS[("Persistent Volume: repo_workspaces\nCloned Repos · Extracted ZIPs\nPersisted bm25s Indexes")]
        ModelCache[("Persistent Volume: hf_cache\nBAAI/bge-small-en-v1.5 & Cross-Encoder")]
    end

    ExtGit["GitHub HTTPS Remotes"]
    ExtLLM["LLM Providers\n(Google Gemini | OpenAI | Local Ollama)"]

    User --> Frontend
    Frontend -->|"REST JSON + CSRF + HttpOnly Cookies"| Backend
    Frontend -->|"SSE Stream (EventSource + Last-Event-ID)"| Backend
    Backend --> PG
    Backend --> Redis
    Backend --> FS
    Backend --> ModelCache
    LLMAdapter --> ExtLLM

    Redis --> Worker
    Worker --> PG
    Worker --> FS
    Worker --> ModelCache
    Worker --> ExtGit
    Worker --> ExtLLM
```

---

## 2. Role of Every Major Component (Beginner-Friendly Guide)

| Component | Technology | What It Does & Why It Exists |
| :--- | :--- | :--- |
| **Web Frontend** | Next.js (App Router), TypeScript, Tailwind CSS, `shadcn/ui`, Framer Motion, Lucide Icons, Space Grotesk + Geist/Inter | Renders the midnight-navy dark glassmorphism UI, handles workspace navigation, streams chat tokens, and displays syntax-highlighted code citations. |
| **Graph Visualizer** | React Flow | Renders the dependency and change-impact graphs interactively with zoom, pan, search, filtering, and static-vs-inferred relationship styling. |
| **API Server** | FastAPI (Python 3.11+), SQLAlchemy 2.0, Pydantic v2 | Validates requests, enforces authentication + CSRF + workspace permissions, runs online hybrid search + graph expansion, and manages SSE chat streams. |
| **Relational + Vector DB** | PostgreSQL 16 + `pgvector` | Single source of truth for workspaces, users, repos, AST chunks, 384-dim vector embeddings (HNSW), graph nodes/edges, chat runs, and eval results. |
| **Queue & Stream Buffer** | Redis 7 | Brokers Celery background tasks, buffers SSE chat run events for seamless reconnection, stores cancellation flags, and enforces API rate limits. |
| **Background Worker** | Celery | Runs long-running CPU/IO workloads asynchronously (ingestion, ZIP extraction, secret scanning, Tree-sitter parsing, embedding, `bm25s` indexing, graph building, evaluations). |
| **Code Parser** | Tree-sitter (Python, JS, TS initially) | Turns source files into syntax trees so we extract whole functions, classes, imports, and exact line numbers instead of blindly chopping text. |
| **Embedding Model** | Sentence Transformers (`BAAI/bge-small-en-v1.5`, 384-dim) | Converts code chunks and questions into numeric vectors so semantically related code is found even when exact words differ. |
| **Lexical Search Engine** | `bm25s` | Fast, memory-efficient BM25 keyword search using a code-aware tokenizer (`camelCase`/`snake_case`) to match exact function names, variables, and error strings. Used as our **single** lexical search system (no duplicate Postgres `tsvector`). |
| **Reranker** | Sentence Transformers `CrossEncoder` (`ms-marco-MiniLM-L-6-v2`) | Compares the user's question directly against the top fused candidates to boost the truly most relevant chunks into the LLM prompt. |
| **Graph Engine** | NetworkX | Builds the codebase dependency graph (files, classes, functions, imports, calls), computes centrality and cycles, powers graph-based RAG context expansion, and runs change-impact traversal. |
| **LLM Adapter Layer** | Common `BaseLLMAdapter` (**Gemini** default, OpenAI, Ollama) | Keeps our RAG code independent of any single AI vendor, supports streaming + structured JSON outputs, and allows automatic fallback if a provider errors. |
| **Container Runtime** | Docker & Docker Compose | Runs all 5 services consistently with persistent volumes and laptop-safe resource caps. |

---

## 3. Core System Flows

### 3.1 Offline Indexing Pipeline (Ingestion → Searchable Knowledge)

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant UI as Next.js Frontend
    participant API as FastAPI Backend
    participant DB as PostgreSQL + pgvector
    participant R as Redis 7
    participant W as Celery Worker

    Dev->>UI: Connect GitHub URL or upload ZIP
    UI->>API: POST /api/v1/repos/github (or /upload) with workspace_id + CSRF
    API->>DB: Create repository + indexing_job (status=queued)
    API->>R: Enqueue index_repository_task(repo_id, job_id)
    API-->>UI: 202 Accepted { repository, job }

    W->>R: Pick up indexing job
    W->>DB: Stage: fetching (10%)
    W->>W: Safe Git clone / Zip-Slip-checked extract + ignore filters
    W->>W: Secret & credential scan (redact detected secrets before indexing)
    W->>DB: Stage: parsing & chunking (30%)
    W->>W: Tree-sitter parse (Python/JS/TS) + fallback text chunking
    W->>DB: Save repository_files & code_chunks (with branch + metadata)
    W->>DB: Stage: embedding (55%)
    W->>W: Batch embed via BAAI/bge-small-en-v1.5 (384-dim)
    W->>DB: Upsert vectors into pgvector + record model name & version
    W->>DB: Stage: building_bm25 (75%)
    W->>W: Build versioned bm25s index in temp staging dir (commit + version + tokenizer config)
    W->>W: Atomically publish bm25s index only after full verification (never overwrite working index)
    W->>DB: Stage: building_graph (90%)
    W->>W: Extract static vs inferred/unresolved relationships -> NetworkX metrics
    W->>DB: Persist graph_nodes & graph_edges + mark repo READY (100%)
```

### 3.2 Online Chat Execution & Resilient SSE Flow (Worker-Executed Two-Operation Pattern)

Why separate run creation (`POST /api/v1/chat/runs`), durable worker execution, and SSE streaming (`GET /api/v1/chat/runs/{run_id}/events`)?
- **Recoverable Execution State:** Running chat execution in a dedicated Celery worker queue (instead of inside an HTTP request handler) means API restarts or client disconnects never orphan an active execution. Run state (`queued` → `running` → `completed` / `cancelled` / `failed`) and heartbeats are durably tracked in PostgreSQL.
- **Reconnection Without Duplication:** Browser `EventSource` reconnects using `Last-Event-ID` and replays missed events directly from Redis Streams without re-invoking the LLM.
- **Cooperative Cancellation:** `POST /api/v1/chat/runs/{run_id}/cancel` sets a Redis cancel flag that the worker checks at every pipeline stage and token chunk.
- **Safe LLM Fallback Rule:** Provider fallback is permitted **only before the first response token is emitted**. Once streaming has started, a mid-stream provider failure emits an SSE `error` event rather than silently switching providers and risking duplicated or contradictory output.

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant UI as Next.js Chat UI
    participant API as FastAPI Backend
    participant DB as PostgreSQL
    participant R as Redis 7 (Broker & Streams)
    participant W as Celery Chat Worker
    participant LLM as LLM Adapter (Gemini / OpenAI / Ollama)

    Dev->>UI: Send question
    UI->>API: POST /api/v1/chat/runs (with CSRF token + session_id)
    API->>DB: Persist user message & chat_run (status=queued)
    API->>R: Enqueue execute_chat_run(run_id) on durable chat queue
    API-->>UI: 201 Created { run_id, session_id, status: "queued" }

    UI->>API: GET /api/v1/chat/runs/{run_id}/events (EventSource + HttpOnly cookie)
    API->>R: XREAD chat:run:{run_id}:events (from Last-Event-ID or 0)

    par Durable Worker Execution
        W->>R: Pick up execute_chat_run(run_id)
        W->>DB: Mark chat_run status=running + heartbeat
        W->>W: Run Stage 4 retrieval (pgvector + versioned bm25s + RRF + Rerank + Context Assembly + Secret Redact)
        W->>R: XADD event="citations" ([E1]..[En] evidence metadata)
        W->>LLM: Start stream (fallback allowed ONLY before first token)
        loop Each Token Chunk
            W->>R: Check cooperative cancel flag; if clear, XADD event="token"
            Note over W,LLM: Once first token emitted, mid-stream failure -> SSE event="error" (no silent fallback)
        end
        W->>W: Validate citations (strip hallucinated [Ex] IDs) & compute real latency/tokens/cost
        W->>DB: Persist assistant message, chat_citations, chat_run_metrics & status=COMPLETED
        W->>R: XADD event="metrics" & event="done"
    and SSE Delivery (Reconnectable)
        R-->>API: Ordered events with Redis Stream IDs
        API-->>UI: id: <stream-id>\nevent: status / citations / token / metrics / done / cancelled / error (+ : heartbeat comments)
    end
```

### 3.3 Change-Impact Analysis Flow

```mermaid
flowchart LR
    Target["Selected File or Symbol"] --> Load["Load Repo Graph\ninto NetworkX DiGraph"]
    Load --> ReverseBFS["Reverse BFS Traversal\n(depth 1..4 dependents)"]
    ReverseBFS --> Classify["Tag Each Path:\nStatic Verified vs Inferred"]
    Classify --> Score["Compute Blast Radius\n(dependents, PageRank,\naffected test files)"]
    Score --> Subgraph["Extract Impact Subgraph\nfor React Flow"]
    Score --> LLM["Optional LLM Brief\n(via Common LLM Adapter,\nwith Static-Only Caveat)"]
    Subgraph --> Response["Impact Analysis Report"]
    LLM --> Response
```

---

## 4. Planned Monorepo Directory Structure

```text
RepoMind/
├── AGENTS.md                        # Engineering rules & invariants
├── docker-compose.yml               # 5-service stack with laptop-safe resource limits
├── .env.example                     # Safe template of all env vars (no real keys)
├── docs/
│   ├── product-specification.md
│   ├── system-architecture.md
│   ├── database-design.md
│   ├── api-contract.md
│   ├── rag-design.md
│   └── security-design.md
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, CORS, CSRF, middleware, lifespan
│   │   ├── core/                    # settings, db, security (Argon2/JWT/CSRF/Fernet), rate_limit, secret_scanner
│   │   ├── models/                  # SQLAlchemy 2.0 ORM models
│   │   ├── schemas/                 # Pydantic v2 schemas
│   │   ├── api/
│   │   │   ├── deps.py              # Auth, CSRF, workspace RBAC & DB dependencies
│   │   │   └── v1/                  # auth, workspaces, repos, jobs, files, search, chat, graph, impact, evals
│   │   ├── services/                # Business logic, ownership/workspace checks, run coordinator
│   │   ├── rag/
│   │   │   ├── parser.py            # Tree-sitter parser (Python, JS, TS) + text fallback
│   │   │   ├── chunker.py           # AST-aware chunker + context enrichment
│   │   │   ├── embedder.py          # Sentence Transformers (BAAI/bge-small-en-v1.5) batch wrapper
│   │   │   ├── bm25_index.py        # Code-aware tokenizer + bm25s index builder/loader
│   │   │   ├── retriever.py         # pgvector + bm25s + RRF + metadata filtering
│   │   │   ├── reranker.py          # Cross-Encoder reranker
│   │   │   ├── graph_expander.py    # 1-hop NetworkX context expansion + deduplication + token budget
│   │   │   ├── llm/                 # Provider-independent LLM layer
│   │   │   │   ├── base.py          # BaseLLMAdapter protocol (stream + structured output + pricing)
│   │   │   │   ├── gemini.py        # Google Gemini adapter (default)
│   │   │   │   ├── openai_adapter.py # OpenAI adapter
│   │   │   │   ├── ollama.py        # Local Ollama adapter
│   │   │   │   └── router.py        # Provider selection, error handling & fallback orchestration
│   │   │   └── evaluator.py         # Recall@5, Precision@5, MRR, nDCG@5, Context Precision, Faithfulness, cost
│   │   ├── graph/
│   │   │   ├── extractor.py         # AST file/class/function/import/call extractor (static vs inferred vs unresolved)
│   │   │   ├── builder.py           # NetworkX DiGraph builder & metrics
│   │   │   └── impact.py            # Reverse BFS & blast-radius scoring
│   │   └── workers/
│   │       ├── celery_app.py        # Celery config (conservative concurrency & memory hygiene)
│   │       └── tasks.py             # Ingestion, indexing, graph, eval & disk cleanup tasks
│   └── tests/
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── next.config.ts
    ├── src/
    │   ├── app/                     # Next.js App Router pages
    │   ├── components/
    │   │   ├── ui/                  # shadcn/ui primitives (midnight navy dark glassmorphism)
    │   │   ├── layout/              # App shell, workspace switcher, navigation
    │   │   ├── dashboard/           # Repo cards, add-repo modal, live progress bars
    │   │   ├── chat/                # SSE EventSource client, cancel/reconnect controls, citations, code viewer
    │   │   ├── graph/               # React Flow canvas, static-vs-inferred edge styles, inspector
    │   │   ├── impact/              # Target selector, blast-radius summary, impact subgraph
    │   │   └── evals/               # Dataset manager, 5-strategy comparison charts, provenance badges
    │   ├── lib/                     # Typed API client (credentials: include + CSRF header), SSE helpers
    │   └── types/                   # Shared TypeScript interfaces matching API contract
    └── public/
```

---

## 5. Docker Compose Service Topology & Laptop-Safe Resource Limits

| Service | Image / Build | Port | Persistent Volumes | Conservative Laptop Limits |
| :--- | :--- | :---: | :--- | :--- |
| `db` | `pgvector/pgvector:pg16` | `5432` | `postgres_data:/var/lib/postgresql/data` | `mem_limit: 1g`, `cpus: 1.5` |
| `redis` | `redis:7-alpine` | `6379` | `redis_data:/data` | `mem_limit: 256m`, `cpus: 0.5`, `--maxmemory 192mb` |
| `backend` | `./backend/Dockerfile` | `8000` | `./backend:/app`, `repo_workspaces:/data/repos`, `hf_cache:/root/.cache/huggingface` | `mem_limit: 2g`, `cpus: 2.0`, `OMP_NUM_THREADS=2` |
| `worker` | `./backend/Dockerfile` (Celery) | — | `./backend:/app`, `repo_workspaces:/data/repos`, `hf_cache:/root/.cache/huggingface` | `mem_limit: 2.5g`, `cpus: 2.0`, `--concurrency=1 --max-tasks-per-child=50`, `OMP_NUM_THREADS=2` |
| `frontend` | `./frontend/Dockerfile` | `3000` | `./frontend:/app` | `mem_limit: 1g`, `cpus: 1.5` |

### Why These Settings Matter on a Normal Laptop
1. **Worker `--concurrency=1` (configurable to `2`):** Sentence Transformers models load ~250–400 MB of RAM per worker process. Running 8 Celery workers by default would exhaust an 8–16 GB laptop immediately; `concurrency=1` keeps indexing fast and rock-solid.
2. **`--max-tasks-per-child=50`:** Periodically recycles the worker child process so Python/PyTorch memory fragmentation never accumulates over long dev sessions.
3. **Shared `hf_cache` volume:** Both `backend` and `worker` reuse the exact same downloaded `BAAI/bge-small-en-v1.5` and Cross-Encoder weights without duplicate downloads.
4. **Shared `repo_workspaces` volume:** Celery writes cloned/extracted files and `bm25s` indexes to `/data/repos/{repo_id}/`, and FastAPI reads them for code viewing and `bm25s` search.

---

## 6. Phased Development Roadmap (Stages 0–9)

| Stage | Focus | Concrete Deliverable |
| :---: | :--- | :--- |
| **Stage 0** | **Foundation & Docker Setup** | Monorepo skeleton, `docker-compose.yml` with laptop-safe resource limits & persistent volumes, Alembic + `pgvector` init, `/api/v1/health` & `/api/v1/ready` (DB, `pgvector`, Redis, Celery checks), Next.js dark glassmorphism landing page (Space Grotesk + Geist/Inter + Lucide) with live connectivity test. |
| **Stage 1** | **Auth, Cookies, CSRF & Workspaces** | Argon2id auth, `HttpOnly` access/refresh cookies, refresh rotation/revocation, CSRF middleware, automatic personal workspace + RBAC, `/register`, `/login`, `/settings`. |
| **Stage 2** | **Repo Ingestion, Secret Scan & Dashboard** | Validated GitHub HTTPS clone (SSRF-protected, encrypted PAT), hardened ZIP upload (Zip-Slip/bomb checks), secret/credential scanner, Celery progress pipeline, Dashboard UI. |
| **Stage 3** | **Tree-sitter Parsing & AST Chunking** | Tree-sitter parsers for Python, JavaScript, and TypeScript (+ text fallback), AST chunker with line numbers and branch metadata, File & Symbol Explorer UI. |
| **Stage 4** | **Embeddings, pgvector, Versioned bm25s, Hybrid RRF & Reranking** | `BAAI/bge-small-en-v1.5` (384-dim) batch embedder, embedding model/version guard, `pgvector` HNSW search, versioned atomic `bm25s` (`code-v1`), RRF fusion, Cross-Encoder reranking, Search Playground, measured benchmark (`COMPLETED`). |
| **Stage 5** | **AI Chat, Provider-Independent LLMs & Clickable Citations** | `BaseLLMAdapter` (**Gemini** default, OpenAI, Ollama + pre-first-token fallback), `context_builder.py` (`[E1]` evidence + secret redaction + `<code_context>`), citation validation, durable Celery `chat` worker + Redis Streams SSE (`POST /api/v1/chat/runs`, `GET /api/v1/chat/runs/{run_id}/events`, cancel, retry), `/chat` & `/settings/ai` (`COMPLETED`). |
| **Stage 6** | **Architecture Graph & Graph-Enhanced RAG** | Tree-sitter file/class/function/import/call extraction (`static_verified` vs `inferred` vs `unresolved`), NetworkX metrics, React Flow interactive graph UI, and Graph-Based Context Expansion wired into retrieval. |
| **Stage 7** | **Code Change-Impact Analysis** | Reverse BFS traversal on NetworkX graph, static-vs-inferred path labeling, blast-radius risk scoring, test file detection, optional AI brief, Impact Analyzer UI. |
| **Stage 8** | **RAG Evaluation Dashboard & Security Hardening** | Evaluation datasets, Celery eval runner for all 5 retrieval modes, all 10 metrics (`Recall@5`, `Precision@5`, `MRR`, `nDCG@5`, `Context Precision`, `Faithfulness`, `Citation Accuracy`, latency, tokens, cost), provenance badges, security audit & tests. |
