# RepoMind — Product Specification

> **Document Status:** Finalized Architecture Design (Pre-Stage 0)
> **Product Name:** RepoMind — AI-Powered Codebase Intelligence Platform
> **Core Capabilities:** Advanced RAG, Hybrid Retrieval (`pgvector` + `bm25s` + RRF + Cross-Encoder + Graph Context Expansion), and Graph-Based Static Code Analysis.
> **Target Audience:** Software engineers, engineering teams, technical leads, and developers onboarding onto unfamiliar codebases.

---

## 1. Vision & Problem Statement

Modern software repositories quickly grow to tens of thousands of lines across dozens of modules. Developers spend a large portion of their time simply **understanding** existing code before making safe changes:

- *"Where is authentication actually enforced?"*
- *"How do the API router, service layer, and database models interact?"*
- *"If I modify this shared helper function, what else in the codebase depends on it?"*

Keyword search (`grep`) misses conceptual questions, while naive copy-pasting into an LLM hits context limits, misses dependencies, and causes hallucinations.

**RepoMind** solves this by combining **static code analysis (Tree-sitter + NetworkX Dependency Graphs)** with **Advanced Retrieval-Augmented Generation (AST-aware chunking + `pgvector` Dense Search + `bm25s` Lexical Search + Reciprocal Rank Fusion + Cross-Encoder Reranking + Graph-Based Context Expansion + Grounded Citations)**. Developers connect a GitHub repository or upload a ZIP archive, and RepoMind builds a searchable semantic and structural understanding of the codebase.

---

## 2. Core User Personas

| Persona | Primary Goal | Key Features Used |
| :--- | :--- | :--- |
| **Onboarding Developer** | Rapidly understand an unfamiliar repository's architecture and code flows. | Streaming AI Chat with citations, Interactive Architecture Graph, File Explorer. |
| **Feature Engineer** | Safely modify code while understanding upstream/downstream dependencies. | Change-Impact Analysis, Hybrid Code Search, Dependency Graph. |
| **Tech Lead / Architect** | Inspect coupling, circular dependencies, and structural hotspots. | Architecture Graph metrics, Blast-Radius Analysis, Repo Health overview. |
| **AI / RAG Engineer** | Measure retrieval quality objectively and compare RAG strategies. | RAG Evaluation Dashboard (`Recall@5`, `Precision@5`, `MRR`, `nDCG@5`, `Context Precision`, `Faithfulness`, cost & latency). |

---

## 3. Feature Requirements & Scope

Every feature below is aligned with our finalized technical decisions and delivered incrementally across Stages 0–9.

### 3.1 Premium Dark Glassmorphism Web Experience
- **Stack:** Next.js (App Router), TypeScript, Tailwind CSS, `shadcn/ui`, Framer Motion, React Flow, **Lucide icons**.
- **Typography:** **Space Grotesk** for headings, **Geist** or **Inter** for body text, and crisp monospace for code blocks and line numbers.
- **Visual Direction:** Midnight navy background (`#070B14` / `#0A1020`), subtle violet and cyan ambient gradients, frosted glass panels (`backdrop-blur-xl`, crisp translucent borders), smooth purposeful transitions (no excessive animation or visual clutter), and responsive desktop/tablet layouts.
- **Functional Integrity:** Every visible control, button, toggle, and filter in the UI must have a working interaction—no dead buttons or decorative placeholder widgets.

### 3.2 User Registration, Authentication & Workspace Access Control
- Email + password account registration and login with **Argon2id** password hashing.
- Secure **`HttpOnly` cookie** session lifecycle using short-lived access tokens, rotating refresh tokens, refresh-token revocation, and **CSRF protection**.
- **Workspace-Based Access Control:** Users belong to workspaces with 4-tier roles (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`). On registration, a default personal workspace (`OWNER`) is created automatically; all resources are scoped to a workspace and verified on the backend.
- User settings page for profile management and optional encrypted GitHub Personal Access Token (PAT) storage (never returned to the frontend).

### 3.3 Repository Management Dashboard
- Professional developer dashboard displaying repositories in the active workspace with:
  - Source type badge (`GitHub` or `ZIP Upload`), branch, commit SHA, language breakdown, file count, chunk count, embedding model version, and graph summary.
  - Real-time indexing status (`Queued`, `Fetching`, `Parsing`, `Chunking`, `Embedding`, `Building BM25`, `Building Graph`, `Ready`, `Failed`) with progress bar and sanitized error messages.
  - Functional controls: **Open Workspace**, **Sync / Re-index**, **Delete Repository**, search, and status filter.
- Clear warning badge when a repository was indexed with an older/different embedding model and requires reindexing.

### 3.4 GitHub Repository Integration
- Connect public repositories via validated HTTPS GitHub URLs (`https://github.com/owner/repo`) with branch selection.
- Connect private repositories using the user's encrypted GitHub PAT (stored securely at rest, injected ephemerally during `git clone`, never exposed to the frontend or LLM).
- Shallow cloning (`git clone --depth 1`) executed safely inside background Celery workers with SSRF and Git-hook protections.

### 3.5 ZIP File Upload
- Drag-and-drop ZIP archive upload for local or private projects.
- Enforced security and resource limits: archive size limit (`50 MB`), cumulative extracted size limit (`250 MB`), file count limit (`5,000`), single file size limit (`1 MB`), ZIP path traversal (Zip-Slip) protection, and symlink rejection.
- Automatic exclusion of vendored dependencies, binaries, lockfiles, and build outputs, plus **secret and credential detection** so detected secrets are redacted before indexing or LLM context assembly.

### 3.6 Source Code Parsing (Tree-sitter) & AST-Aware Chunking
- Parses source files into syntax trees using **Tree-sitter** for symbol extraction, function identification, class identification, imports, and exact source line tracking (`start_line`, `end_line`).
- **Initial Supported Languages (Tree-sitter AST):**
  - **Python** (`.py`)
  - **JavaScript** (`.js`, `.jsx`, `.mjs`, `.cjs`)
  - **TypeScript** (`.ts`, `.tsx`)
- **Non-Code Project Context Fallback:** Structured text chunking for project documentation and configs (e.g., `README.md`, `package.json`, `pyproject.toml`, YAML, SQL, Dockerfile) with line tracking.
- **Future Language Roadmap (Explicitly Deferred):** Java, Go, and Rust will be added in future versions after the core platform is complete.

### 3.7 Embeddings & Vector Storage (PostgreSQL + pgvector)
- Initial embedding model: **`BAAI/bge-small-en-v1.5`** (**384-dimensional** dense vectors) via **Sentence Transformers**.
- Supports batch embedding generation, persistent local model caching via Docker volume, and configurable model selection via environment variables.
- Stores embedding model name, version, and dimension with repository index metadata; enforces reindexing whenever the configured embedding model changes.
- Persists vectors in **PostgreSQL 16 + `pgvector`** with an HNSW cosine index.

### 3.8 Hybrid Retrieval, Reranking & Graph-Based Context Expansion
- **Dense Retrieval:** PostgreSQL `pgvector` HNSW cosine similarity search.
- **Lexical Retrieval:** **`bm25s`** as the single primary lexical search engine with code-aware tokenization (`camelCase` and `snake_case` splitting plus exact identifier preservation).
- **Reciprocal Rank Fusion (RRF):** Combines dense and `bm25s` rankings cleanly.
- **Cross-Encoder Reranking:** Deeply scores top fused candidates jointly with the query (`cross-encoder/ms-marco-MiniLM-L-6-v2`).
- **Graph-Based Context Expansion:** Optionally enriches top reranked chunks with closely connected 1-hop structural neighbors (e.g., imported symbol definitions or parent classes) while enforcing context deduplication and strict token-window budgets.
- **Metadata Filtering:** Supports filtering by `repository`, `file` (or path prefix), `language`, and `branch`.

### 3.9 Provider-Independent AI Chat with Citations & Resilient SSE Streaming
- **Primary LLM Provider:** **Google Gemini** (via configurable model name, e.g., `gemini-3.5-flash-lite`), built behind a clean **provider-independent LLM adapter interface** supporting:
  - **Google Gemini** (initial default)
  - **OpenAI**
  - **Local Ollama models**
  - Configurable provider fallback and unified streaming + structured output support.
- **Two-Operation SSE Chat Protocol:**
  - `POST /api/v1/chat/runs` creates and enqueues a persisted chat execution run on the Celery `chat` worker.
  - `GET /api/v1/chat/runs/{run_id}/events` streams execution events (`status`, `citations`, `token`, `metrics`, `done`, `cancelled`, `error`, plus `: heartbeat` SSE keep-alive comments) with **reconnection** (`Last-Event-ID`), **run cancellation** (`POST /api/v1/chat/runs/{run_id}/cancel`), **retry/regeneration** (`POST /api/v1/chat/runs/{run_id}/retry`), and full conversation, metrics, and feedback persistence.
- Grounded answers with validated clickable inline evidence citation badges (`[E1]`, `[E2]`) that open the original syntax-highlighted **Code Viewer** scrolled directly to the cited lines (`start_line`..`end_line`). Any hallucinated citation IDs not in the retrieved evidence set are stripped by the backend validator.

### 3.10 Interactive Architecture & Dependency Graph (NetworkX + React Flow)
- Built during indexing using Tree-sitter and modeled in **NetworkX**.
- Extracts file dependencies, function relationships, class relationships, import relationships, and available call relationships.
- **Honest Static-Analysis Labeling:** Visually and semantically distinguishes **statically identified** relationships from **inferred** or **unresolved** relationships. RepoMind never claims static analysis proves runtime execution behavior.
- Interactive **React Flow** visualization with zoom/pan, search, directory/type filters, confidence/resolution-type badges, circular-dependency highlights, and node metrics inspector.

### 3.11 Code Change-Impact Analysis
- Reverse dependency traversal on the NetworkX graph (`depth 1–4`) starting from one or more selected files or symbols.
- Reports direct vs. transitive dependents, blast-radius risk score, statically verified vs. inferred dependency paths, likely affected test files, an interactive React Flow impact subgraph, and an optional LLM-generated impact brief (clearly framed as static dependency guidance).

### 3.12 RAG Evaluation Dashboard
- Create evaluation datasets per repository (`question`, `expected_files`, `expected_symbols`, `reference_answer`) and run asynchronous evaluation jobs via Celery.
- Measures:
  - **Retrieval Quality:** `Recall@5`, `Precision@5`, `MRR`, `nDCG@5`, `Context Precision`.
  - **Generation & Grounding Quality:** `Faithfulness`, `Citation Accuracy`.
  - **Operational Efficiency:** `Retrieval Latency`, `Token Consumption`, `Cost per Query`.
- Compares all 5 retrieval strategies side by side:
  1. Vector-only (`vector`)
  2. BM25-only (`bm25`)
  3. Hybrid (`hybrid`)
  4. Hybrid + Reranking (`hybrid_rerank`)
  5. Graph-Enhanced (`graph_enhanced`)
- **Strict Integrity:** Never fabricates benchmark numbers; every run and score explicitly labels whether it is an **actual measured result**, **sample data**, or **manually reviewed**.

### 3.13 Asynchronous Background Processing & Docker Dev Environment
- All heavy jobs (ingestion, ZIP extraction, Tree-sitter parsing, embedding, `bm25s` indexing, NetworkX graph generation, and evaluation runs) execute asynchronously in **Celery** workers backed by **Redis 7**.
- Single-command `docker compose up` with persistent volumes for PostgreSQL, Redis, repository workspaces, and Hugging Face model caches, tuned with conservative worker concurrency and memory limits suitable for a standard developer laptop.

---

## 4. Planned Frontend Pages & Navigation Map

```text
/                                 → Public Landing Page (Midnight navy dark glassmorphism hero, RAG pipeline overview, CTA)
/login                            → User Login Page
/register                         → User Registration Page
/dashboard                        → Protected Workspace Dashboard (Active workspace overview, RBAC role, Stage 2+ repos)
/workspaces                       → Workspace & Member Management (Create, switch, rename, invite/role RBAC, delete)
/settings                         → Account Profile & Encrypted GitHub PAT Settings
/settings/ai                      → AI Provider & Model Settings (Gemini / OpenAI / Ollama availability & workspace defaults)
/settings/security                → Security Center (Password rotation, active sessions, audit log, logout / logout-all)
/chat                             → Streaming AI Chat Workspace (Grouped repo conversations, SSE token stream, retrieval config, metrics, [E1] citation code viewer)
/repos/[repoId]                   → Repository Overview (Stats, language breakdown, job history, file inventory, secret scan findings)
/repos/[repoId]/explorer          → Interactive File & Symbol Explorer (Folder tree, syntax-highlighted code viewer, symbols, chunks, imports)
/repos/[repoId]/search            → Hybrid Search Playground (Vector, BM25, Hybrid, Hybrid+Rerank, branch/language/file filters, score inspector)
/repos/[repoId]/graph             → Interactive Architecture & Dependency Graph (React Flow, static vs inferred legend, inspector)
/repos/[repoId]/impact            → Code Change-Impact Analyzer (Target picker, hop depth, risk card, impact subgraph, AI brief)
/repos/[repoId]/evaluations       → RAG Evaluation Dashboard (Datasets, 5-strategy comparison, provenance badges, per-case audit)
```

---

## 5. Non-Functional Requirements

| Category | Target / Standard |
| :--- | :--- |
| **Laptop Friendliness** | Runs smoothly on an 8–16 GB RAM dev laptop using conservative Celery concurrency (`1–2`) and container memory caps. |
| **Indexing Throughput** | Medium repo (~500 files, ~3,000 chunks) indexes in ~1–3 minutes on CPU. |
| **Retrieval Latency** | Hybrid + Rerank + Graph Expansion completes in `< 1.2s` (excluding LLM generation) for repos up to 20,000 chunks. |
| **Streaming Resilience** | SSE stream supports automatic browser reconnection (`Last-Event-ID`) and explicit user cancellation. |
| **Security & Privacy** | Zero execution of uploaded code; zero secrets sent to frontend or LLM; CSRF + `HttpOnly` cookies + workspace isolation. |
| **Accessibility & Polish** | Keyboard navigation, accessible contrast on dark glass surfaces, `prefers-reduced-motion` support, zero dead UI controls. |

---

## 6. Explicitly Deferred Scope (Post-Initial Release)

- Additional Tree-sitter language grammars: **Java, Go, Rust**.
- Multi-repository cross-project dependency stitching.
- Live GitHub webhooks for automatic re-indexing on push.
- Automated PR generation or direct Git write-back.
- Enterprise SSO (SAML/OIDC) and billing integrations.
