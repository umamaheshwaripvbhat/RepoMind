# RepoMind — System Architecture & Pipeline Reference

This document details the implemented architecture of **RepoMind v1.0** across Stages 0–7, including ingestion, Tree-sitter AST parsing, hybrid retrieval, durable worker-backed SSE chat, NetworkX architecture graphs, and Stage 7 Change-Impact Analysis.

---

## 1. End-to-End Service Topology

```mermaid
flowchart LR
    User["Developer Browser (Next.js App Router)"] -->|"HttpOnly Cookies + X-CSRF-Token"| API["FastAPI Backend (/api/v1)"]
    API -->|"SQLAlchemy 2.0 + pgvector (384d HNSW)"| PG["PostgreSQL 16 + pgvector"]
    API -->|"Rate Limiting + Job/Chat SSE Streams"| Redis["Redis 7 (Broker + Streams)"]
    Redis -->|"Queues: default, indexing, chat, evals"| Worker["Celery Worker (concurrency=1)"]
    Worker -->|"Sanitized Clones & Atomic BM25S Indexes"| Vol["Persistent Volumes (/data/repos, HF Cache)"]
    Worker -->|"Persist Symbols, Chunks, Vectors, Graphs, Impact"| PG
    Worker -->|"Publish Ordered SSE Events"| Redis
    Worker -->|"Pre-First-Token Fallback Only"| LLM["LLM Adapter (Gemini / OpenAI / Ollama)"]
```

---

## 2. Repository Ingestion, Secret Scanning & Indexing Pipeline

Every repository is treated strictly as **untrusted static text**. Uploaded or cloned source code is never executed.

```mermaid
flowchart TD
    In["GitHub HTTPS URL or ZIP Archive"] --> Guard["SSRF + URL Validator / Zip-Slip + Symlink + Bomb Guard"]
    Guard --> Scan["Secret Scanner (Gitleaks + Regex Rules)"]
    Scan -->|"Exclude Sensitive Files & Redact Secrets"| Parse["Tree-sitter AST Parser (Python, JS, TS/TSX)"]
    Parse --> Sym["Extract Symbols, Imports & Line Ranges (1-based)"]
    Sym --> Chunk["AST-Aware Chunker (Coalesced Module Blocks + Overlap)"]
    Chunk --> Embed["BAAI/bge-small-en-v1.5 (384-dim Normalized Vectors)"]
    Chunk --> BM25["Versioned bm25s Index (code-v1 Tokenizer)"]
    Embed -->|"Content-Hash Dedup"| PGV["PostgreSQL pgvector HNSW Index"]
    BM25 -->|"Staging Dir -> Verify -> Atomic Rename"| Disk["Atomic Published BM25S Directory"]
```

**Index Consistency Invariants:**
- Every vector index records `embedding_model`, `embedding_model_version`, and `embedding_dim` (`384`). Changing embedding models triggers a reindex requirement rather than mixing incompatible vectors.
- Every `bm25s` index records `commit_sha`, `index_version`, and `tokenizer_config`, builds in a staging directory, verifies loadability, and atomically publishes without overwriting a working index on failure.

---

## 3. Hybrid Retrieval, Reranking & Durable SSE Chat Sequence

```mermaid
sequenceDiagram
    participant UI as Next.js Chat UI
    participant API as FastAPI (/api/v1)
    participant Redis as Redis 7 Streams
    participant Worker as Celery Chat Worker
    participant Store as pgvector + bm25s + Graph
    participant LLM as Gemini / OpenAI / Ollama

    UI->>API: POST /api/v1/chat/runs (question, mode, enable_graph_expansion)
    API->>Redis: Enqueue chat run task
    API-->>UI: 202 Accepted (run_id, events_url)
    UI->>API: GET /api/v1/chat/runs/{run_id}/events (SSE + Last-Event-ID)
    Worker->>Store: Dense pgvector search + Lexical bm25s search
    Worker->>Worker: Reciprocal Rank Fusion (RRF, k=60)
    Worker->>Worker: Optional Cross-Encoder Reranking (ms-marco-MiniLM-L-6-v2)
    Worker->>Store: Optional 1-Hop Architecture Graph Context Expansion
    Worker->>Worker: Assemble Grounded Context ([E1]..[En] + <code_context> fence)
    Worker->>LLM: Stream prompt (fallback allowed ONLY before first token)
    LLM-->>Worker: Token chunks
    Worker->>Redis: Publish ordered token & citation events
    Redis-->>API: Stream events to client
    API-->>UI: SSE token, citation, and done events (keep-alive comments)
    Worker->>Worker: Validate & strip invalid [Exx] citations before DB persist
```

---

## 4. NetworkX Architecture Graph (Static vs. Inferred Honesty)

RepoMind builds a versioned `networkx.MultiDiGraph` persisted atomically in PostgreSQL (`graph_index_versions`, `graph_nodes`, `graph_edges`).

```mermaid
flowchart LR
    AST["Stage 3 AST Records (Files, Symbols, Imports)"] --> Builder["NetworkX MultiDiGraph Builder"]
    Builder --> Static["Static Verified Edges (Confidence 0.85 - 1.0)"]
    Builder --> Inferred["Inferred Edges (Confidence 0.50 - 0.65)"]
    Builder --> Unresolved["Unresolved References (Explicitly Tracked)"]

    Static --> S1["ast_structural (CONTAINS, DEFINES)"]
    Static --> S2["static_import_resolved (Python & TS ESM .js -> .ts)"]
    Static --> S3["static_imported_symbol / static_same_file / static_class_member"]
    Inferred --> I1["inferred_unique_symbol (Unique Repo-Wide Name Match)"]
    Unresolved --> U1["Dynamic Calls, External Packages, Runtime Reflection"]
```

- **Static analysis honesty:** Every edge stores both `resolution_method` and calibrated `confidence`. RepoMind never claims that static AST analysis proves runtime execution behavior.

---

## 5. Stage 7 Change-Impact Analysis Pipeline

```mermaid
flowchart TD
    Input["Change Input (Git Diff / Unified Diff / Manual Selection)"] --> Norm["Normalize Change Set & Validate Paths"]
    Norm --> Seeds["Resolve Changed Seed Nodes in Active Graph Version"]
    Seeds --> Traverse["Bounded Reverse-Dependency Traversal (Direct + Transitive)"]
    Traverse --> Score["Deterministic Impact Scoring (0-100) & Risk Classification"]
    Traverse --> Tests["Regression Test Candidate Discovery (Static Links)"]
    Traverse --> APIs["Affected API Endpoint Discovery (FastAPI / Express)"]
    Score --> Persist["Persist Versioned Report in PostgreSQL"]
    Tests --> Persist
    APIs --> Persist
    Persist --> View["Interactive Impact Dashboard + React Flow Propagation Graph"]
```

- **Known static-analysis trade-off:** Package barrel re-exports (e.g., `src/flask/__init__.py`) can cause transitive fan-out into downstream modules that import the package root, prioritizing high recall (`1.000` in Phase 2 testing) over silent false negatives.
