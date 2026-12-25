# RepoMind — Backend API Contract

> **Base URL:** `/api/v1`
> **Formats:** JSON (`application/json`), Multipart Form Data (ZIP upload), Server-Sent Events (`text/event-stream`).
> **Authentication:** Short-lived JWT access token (`access_token`) + rotating opaque refresh token (`refresh_token`) delivered via secure **`HttpOnly` cookies** (`SameSite=Lax`, `Secure` in production).
> **CSRF Protection:** All state-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) require a matching `X-CSRF-Token` header paired with the `csrf_token` cookie (Double-Submit Cookie pattern) plus `Origin`/`Referer` validation.

---

## 1. Standard Conventions

### 1.1 Standard Error Envelope
All non-2xx responses return:
```json
{
  "error": {
    "code": "EMBEDDING_MODEL_MISMATCH",
    "message": "Repository was indexed with an older embedding model and must be re-indexed before querying.",
    "details": {
      "indexed_model": "BAAI/bge-small-en-v1.5@v1.0",
      "active_model": "BAAI/bge-small-en-v1.5@v1.5"
    },
    "request_id": "req_8f2c1a9b"
  }
}
```

### 1.2 Standard Pagination Envelope
List endpoints support `?page=1&page_size=20`:
```json
{
  "items": [],
  "total": 42,
  "page": 1,
  "page_size": 20
}
```

### 1.3 Timestamp & Date Consistency
- All non-null API timestamps serialize strictly as **ISO 8601 UTC** strings ending in `Z` (e.g., `2026-12-23T17:05:12.123456Z`).
- All nullable date/time fields serialize as `string | null` (JSON `null` when absent).

---

## 2. System, Health & Readiness Endpoints

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/v1/health` | Public | Fast liveness check confirming the FastAPI service process is running and exposing safe non-secret runtime metadata. |
| `GET` | `/api/v1/ready` | Public | Full readiness check verifying PostgreSQL, `pgvector` extension, Redis 7, and Celery worker connectivity (returns `503` if any critical dependency is unavailable). |

**Response `200 OK` (`GET /api/v1/health`):**
```json
{
  "status": "ok",
  "service": "repomind-backend",
  "version": "0.1.0",
  "environment": "development"
}
```

**Response `200 OK` (`GET /api/v1/ready`):**
```json
{
  "status": "ready",
  "checks": {
    "database": { "status": "ok", "latency_ms": 4 },
    "pgvector": { "status": "ok", "version": "0.8.0" },
    "redis": { "status": "ok", "latency_ms": 2 },
    "celery": { "status": "ok", "workers": 1 }
  },
  "runtime": {
    "embedding_model": "BAAI/bge-small-en-v1.5",
    "embedding_dim": 384,
    "llm_primary_provider": "gemini",
    "llm_fallback_provider": "ollama"
  }
}
```

---

## 3. Authentication, CSRF & Workspace Access Control Endpoints

| Method | Endpoint | Auth / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/v1/auth/csrf` | Public | Issues/refreshes `repomind_csrf_token` cookie and returns `{ "csrf_token": "..." }` for client initialization. |
| `POST` | `/api/v1/auth/register` | Public + CSRF | Register user (Argon2id hash, terms acceptance), create default personal workspace (`OWNER`), set `HttpOnly` auth cookies (rate-limited). |
| `POST` | `/api/v1/auth/login` | Public + CSRF | Authenticate user (`email`, `password`, `remember_me`); sets `HttpOnly` access + refresh cookies and fresh CSRF token (rate-limited). |
| `POST` | `/api/v1/auth/refresh` | Refresh Cookie + CSRF | Rotates refresh session (detects reuse and revokes token family on replay) and issues new `HttpOnly` cookies. |
| `POST` | `/api/v1/auth/logout` | Cookie + CSRF | Revokes current refresh session and clears `HttpOnly` auth cookies. |
| `POST` | `/api/v1/auth/logout-all` | Cookie + CSRF | Revokes **all** active refresh sessions for the user and clears auth cookies. |
| `GET` | `/api/v1/auth/me` | Cookie | Returns authenticated user profile (`id`, `email`, `full_name`, `github_connection_status`: `"not_connected" \| "connected" \| "expired"`), accessible workspaces with role, active session count, and `csrf_token`. |
| `PATCH` | `/api/v1/auth/me` | Cookie + CSRF | Update `full_name` or set/clear Fernet-encrypted `github_pat`. |
| `POST` | `/api/v1/auth/change-password` | Cookie + CSRF | Verify current password, update Argon2id hash, and revoke other active sessions. |
| `POST` | `/api/v1/auth/forgot-password` | Public + CSRF | Non-enumerating password reset request entry point (rate-limited, audit-logged). |
| `GET` | `/api/v1/auth/sessions` | Cookie | List active refresh sessions for the current user (`is_current`, IP, user agent, expiry). |
| `GET` | `/api/v1/auth/audit-events` | Cookie | List recent authentication audit events for the current user. |
| `POST` | `/api/v1/workspaces` | Cookie + CSRF | Create a new workspace (caller assigned `OWNER`). |
| `GET` | `/api/v1/workspaces` | Cookie | List workspaces the current user belongs to and their role (`owner`, `admin`, `member`, `viewer`). |
| `GET` | `/api/v1/workspaces/{workspace_id}` | Viewer | Get workspace details and member directory (returns `404` if not a member). |
| `PATCH` | `/api/v1/workspaces/{workspace_id}` | Admin + CSRF | Rename workspace (`OWNER` or `ADMIN`). |
| `DELETE` | `/api/v1/workspaces/{workspace_id}` | Owner + CSRF | Delete non-personal workspace (`OWNER` only). |
| `GET` | `/api/v1/workspaces/{workspace_id}/members` | Viewer | List workspace members. |
| `POST` | `/api/v1/workspaces/{workspace_id}/members` | Admin + CSRF | Add registered user to workspace with role (`ADMIN` limited to `MEMBER`/`VIEWER`; `OWNER` may assign any role). |
| `PATCH` | `/api/v1/workspaces/{workspace_id}/members/{member_user_id}` | Admin + CSRF | Update member role (enforces `OWNER`/`ADMIN` hierarchy & protects sole `OWNER`). |
| `DELETE` | `/api/v1/workspaces/{workspace_id}/members/{member_user_id}` | Admin + CSRF | Remove member from workspace (enforces hierarchy & protects sole `OWNER`). |

> **Workspace RBAC Rule:** Every workspace and resource endpoint verifies `workspace_members` membership and role (`viewer` < `member` < `admin` < `owner`) on the backend. Non-members receive `404` to prevent UUID enumeration; members with insufficient role receive `403`.

---

## 4. Repository Management, Secret Scanning & Background Jobs Endpoints

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/v1/repos` | Viewer | List repositories in workspace (`?workspace_id=...&status=...&q=...`). |
| `POST` | `/api/v1/repos/github` | Member + CSRF | Validate GitHub HTTPS URL, branch, size & access; create repo and enqueue Celery ingestion (`202`). |
| `POST` | `/api/v1/repos/upload` | Member + CSRF | Upload `.zip` archive (`multipart/form-data`: `workspace_id`, `name`, `file`), enforce size/Zip-Slip/bomb guards, enqueue ingestion (`202`). |
| `GET` | `/api/v1/repos/{repo_id}` | Viewer | Repository metadata, language stats, file count, secret-scan summary, `parsing_error_count`, symbol/chunk counts, and recent job history. |
| `PATCH` | `/api/v1/repos/{repo_id}` | Admin + CSRF | Rename repository (`OWNER` or `ADMIN`). |
| `DELETE` | `/api/v1/repos/{repo_id}` | Owner + CSRF | Delete repository, cancel active jobs, cascade DB rows, and wipe workspace storage directory. |
| `GET` | `/api/v1/repos/{repo_id}/files` | Viewer | List inventoried repository files (`parser_type`: `tree_sitter\|fallback\|none`, `parse_status`: `pending\|parsed\|partial\|failed\|skipped`; supports `?language=python&prefix=src/&include_excluded=true`). |
| `GET` | `/api/v1/repos/{repo_id}/findings` | Viewer | List safe secret-scan findings (`severity`: `critical\|high\|medium\|low\|info`, `action_taken`: `excluded\|redacted\|ignored\|review_required`, keyed HMAC-SHA256 fingerprint, remediation—never plaintext secrets). |
| `PATCH` | `/api/v1/repos/{repo_id}/findings/{finding_id}` | Admin + CSRF | Mark or unmark a secret scan finding as a false positive (`action_taken` → `ignored`). |
| `GET` | `/api/v1/repos/{repo_id}/jobs` | Viewer | Indexing job history for a repository (uses `job.id`; internal `celery_task_id` is not exposed). |
| `GET` | `/api/v1/jobs/{job_id}` | Viewer | Current job state (`QUEUED`, `FETCHING`, `EXTRACTING`, `SCANNING`, `PARSING`, `CHUNKING`, `EMBEDDING`, `BM25_INDEXING`, `FAILED`, `CANCELLED`, `COMPLETED`), progress, retry count, and timestamps (`celery_task_id` kept internal). |
| `GET` | `/api/v1/jobs/{job_id}/events` | Viewer | Redis-backed SSE stream pushing sequenced progress events (`event_id`, monotonic `sequence`, `state`, `progress_pct`, `timestamp`) for duplicate/missed-event detection on reconnect. Terminates only on `TERMINAL_JOB_STATES = {"COMPLETED", "FAILED", "CANCELLED"}`. |
| `POST` | `/api/v1/jobs/{job_id}/cancel` | Member + CSRF | Cooperatively cancel a queued or running indexing job. |
| `POST` | `/api/v1/jobs/{job_id}/retry` | Member + CSRF | Retry a `FAILED` or `CANCELLED` indexing job (`202`). |

> **Per-Stage Job Lifecycle vs. Repository Milestones:** RepoMind executes each major pipeline stage as its own `IndexingJob` (Stage 2 ingestion job, Stage 3 AST parsing job, Stage 4 embedding/BM25 job). Every job uses the unified `JobState` enum (`QUEUED`, `FETCHING`, `EXTRACTING`, `SCANNING`, `PARSING`, `CHUNKING`, `EMBEDDING`, `BM25_INDEXING`, `FAILED`, `CANCELLED`, `COMPLETED`) and ends strictly in `TERMINAL_JOB_STATES = {"COMPLETED", "FAILED", "CANCELLED"}`. Repository lifecycle milestones (`queued`, `ingesting`, `ready_for_parsing`, `parsing`, `ready_for_embedding`, `indexing`, `ready`, `failed`, `cancelled`) are tracked on `RepositorySummary.status`—using `indexing` while embeddings and BM25 indexes are being built and `ready` once the repository is fully searchable—so intermediate milestones are never treated as terminal job states.

---

## 5. Stage 3 AST Parsing, File Explorer, Symbols, Chunks & Imports Endpoints

**Coordinate System Contract (Backend Tree-sitter ↔ Frontend Viewer):**
- **Line numbers (`start_line`, `end_line`):** Strictly **1-based inclusive** (`1 <= start_line <= end_line`). If a Tree-sitter node ends at column `0` on the following line (immediately after a newline), the parser normalizes `end_line` back to the last line of the node so line highlights never spill onto the next line.
- **Column numbers (`start_column`, `end_column`):** Strictly **1-based inclusive Unicode character columns** computed from the UTF-8 line slice (converting Tree-sitter's 0-based inclusive start / 0-based exclusive end UTF-8 byte offsets into 1-based inclusive character offsets). Single-line spans satisfy `1 <= start_column <= end_column`.
- **Security:** Excluded files (e.g., `.env`, private keys) return `403 FILE_EXCLUDED_FOR_SECURITY` on content requests and have `parser_type = "none"`, `parse_status = "skipped"`.

**Frozen Stage 3 Enum & Record Contracts:**
- `ParserType`: `"tree_sitter" | "fallback" | "none"`
- `ParseStatus`: `"pending" | "parsed" | "partial" | "failed" | "skipped"`
- `SymbolType`: `"function" | "class" | "method" | "interface" | "type" | "enum" | "property" | "module"`
- `CodeSymbolItem`: `{ id, repository_id, file_id, name, qualified_name, symbol_type, language, parent_symbol_id, start_line, end_line, start_column, end_column, signature, content_hash, ... }`
- `CodeChunkItem`: `{ id, repository_id, file_id, symbol_ids, chunk_type, start_line, end_line, content, content_hash, token_count, ... }`
- `RepositorySummary`: includes `parsing_error_count`, `symbol_count`, `chunk_count`, `current_index_version`, and `last_parsed_at`.

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `POST` | `/api/v1/repos/{repo_id}/parse` | Member + CSRF | Start a Stage 3 Tree-sitter parsing & AST-aware chunking job (`202 Accepted`; transitions repository to `ready_for_embedding`). |
| `GET` | `/api/v1/repos/{repo_id}/parsing-status` | Viewer | Current parsing status, `current_index_version`, symbol/chunk counts, latest parsing job, and non-fatal syntax errors. |
| `GET` | `/api/v1/repos/{repo_id}/files/{file_id}/content` | Viewer | Retrieve secret-redacted source code and file parsing metadata (blocks excluded secret files with `403`). |
| `GET` | `/api/v1/repos/{repo_id}/files/{file_id}/symbols` | Viewer | List extracted AST symbols for a file with parent-child links, signatures, parameters, and 1-based line ranges. |
| `GET` | `/api/v1/repos/{repo_id}/files/{file_id}/chunks` | Viewer | List AST-aware or deterministic fallback code chunks generated for a file (including `embedding_text` and token count). |
| `GET` | `/api/v1/repos/{repo_id}/files/{file_id}/imports` | Viewer | List extracted static import and re-export statements for a file. |
| `GET` | `/api/v1/repos/{repo_id}/symbols` | Viewer | Search extracted symbols across the repository (`?q=...&symbol_type=...&language=...`). |
| `GET` | `/api/v1/repos/{repo_id}/symbols/{symbol_id}` | Viewer | Detailed symbol record including parent/children symbols, static relationships, and associated code chunks. |

---

## 6. Stage 4 Indexing, Version Tracking & Hybrid Search Playground Endpoints

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `POST` | `/api/v1/repos/{repo_id}/index` | Member + CSRF | Enqueue Stage 4 embedding (`BAAI/bge-small-en-v1.5`, 384d) + versioned `bm25s` build (`202 Accepted`). Supports `{ "batch_size": 32, "force_rebuild": false }`. Reuses unchanged chunk embeddings automatically unless `force_rebuild=true`. |
| `GET` | `/api/v1/repos/{repo_id}/indexing-status` | Viewer | Inspect commit SHA, `chunk_index_version` (`current_index_version`), `vector_index_version`, `bm25_index_version`, tokenizer config, embedding model/version/dim, reranker config, `reindex_required` mismatch guard, and latest indexing job. |
| `POST` | `/api/v1/repos/{repo_id}/search` | Viewer + CSRF | Execute retrieval in `vector`, `bm25`, `hybrid`, or `hybrid_reranked` mode (`RetrievalRequest` → `RetrievalResponse` with `RetrievedCodeChunk[]`, `retrieval_sources`, `dense_score`, `bm25_score`, `rrf_score`, `rerank_score`, `candidate_count`, `latency_ms`, `embedding_model`, `embedding_dimensions`, `vector_index_version`, and `bm25_index_version`). Blocks mismatched embedding models/dimensions with `409 REINDEX_REQUIRED`. |

### Version Identifier Semantics
RepoMind tracks the repository AST snapshot and its two search indexes independently so each layer can be audited, rebuilt, or rolled back cleanly without ambiguity:

| Identifier | Scope | Meaning |
| :--- | :--- | :--- |
| **`current_index_version`** | Repository AST & Chunk Snapshot | Identifies the active Stage 3 Tree-sitter parsing & AST-aware chunking snapshot (`code_symbols`, `code_chunks`, `file_imports`, `symbol_relationships`). Changes whenever source files are re-parsed. |
| **`vector_index_version`** | Dense Embedding Build (`pgvector`) | Identifies the active dense vector build generated over `current_index_version` using `(embedding_model, embedding_model_version, embedding_dim)`. Re-embedding (e.g., after a model change or `force_rebuild`) mints a new `vector_index_version` while referencing the same `current_index_version`. |
| **`bm25_index_version`** | Lexical Index Build (`bm25s`) | Identifies the active atomically published `bm25s` directory on disk (`/data/repos/{repo_id}/bm25s/{bm25_index_version}/`), permanently bound to `commit_sha`, `current_index_version`, and `bm25_tokenizer_config` (`manifest.json`). Rebuilding BM25S atomically swaps `bm25_index_version` without overwriting a working index. |

**Request (`RetrievalRequest`):**
```json
{
  "query": "how does refresh token rotation detect reuse?",
  "mode": "hybrid_reranked",
  "top_k": 5,
  "candidate_limit": 30,
  "filters": {
    "branch": "main",
    "languages": ["python", "typescript"],
    "file_paths": ["backend/app/services/auth_service.py"]
  }
}
```
- Valid `mode` values: `"vector"` | `"bm25"` | `"hybrid"` | `"hybrid_reranked"`.

**Response `200 OK` (`RetrievalResponse`):**
```json
{
  "query": "how does refresh token rotation detect reuse?",
  "mode": "hybrid_reranked",
  "candidate_count": 20,
  "latency_ms": 196.4,
  "embedding_model": "BAAI/bge-small-en-v1.5",
  "embedding_dimensions": 384,
  "vector_index_version": "vec-20261223231500-a1b2c3d4",
  "bm25_index_version": "bm25-20261223231500-a1b2c3d4",
  "results": [
    {
      "chunk_id": "9f11...",
      "file_id": "3a7e...",
      "file_path": "backend/app/services/auth_service.py",
      "language": "python",
      "symbol_name": "rotate_refresh_token",
      "start_line": 84,
      "end_line": 122,
      "content": "def rotate_refresh_token(...): ...",
      "rank": 1,
      "retrieval_sources": ["vector", "bm25"],
      "dense_score": 0.85,
      "bm25_score": 12.14,
      "rrf_score": 0.0325,
      "rerank_score": 8.12
    }
  ]
}
```

---

## 7. Stage 5 AI Chat, Conversations, Citations, Feedback & Provider Settings Endpoints

Chat execution runs inside a **dedicated background Celery worker queue (`chat`)**, decoupled from the FastAPI HTTP lifecycle. FastAPI creates durable `chat_runs` records and serves ordered SSE events from Redis Streams (`chat:run:{run_id}:events`)—guaranteeing recoverable execution state, safe reconnection via `Last-Event-ID`, zero duplicate LLM runs, and cooperative cancellation.

### 7.1 Conversations, Chat Runs, Feedback & Provider Endpoints

**Conversation Ownership & Workspace Access Model:**
- `ConversationSummary.user_id` always identifies the conversation owner (creator).
- Conversations are **private to their owner within `workspace_id`**: `GET /api/v1/conversations` returns only the authenticated user's own conversations.
- Workspace `OWNER` and `ADMIN` members may inspect, rename, cancel, or delete conversations within their workspace for moderation/audit purposes.
- Other members (`MEMBER` / `VIEWER`) in the same workspace and users outside the workspace receive `404` on reads and `403`/`404` on mutations.
- `ChatRole` is strictly `"user" | "assistant"`; internal system prompts remain backend-only and are never stored or returned as conversation messages.

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `POST` | `/api/v1/conversations` | Viewer + CSRF | Create a new repository-scoped conversation. |
| `GET` | `/api/v1/conversations` | Viewer | List current user's conversations in a workspace (`?workspace_id=...&repository_id=...&q=...`). |
| `GET` | `/api/v1/conversations/{conversation_id}` | Owner / Admin | Load full conversation history, validated `[E1]` citations, execution metrics, and feedback. |
| `PATCH` | `/api/v1/conversations/{conversation_id}` | Owner / Admin + CSRF | Rename a conversation. |
| `DELETE` | `/api/v1/conversations/{conversation_id}` | Owner / Admin + CSRF | Delete a conversation and cancel any active chat runs. |
| **`POST`** | **`/api/v1/chat/runs`** | Viewer + CSRF | **Create a durable chat execution run**, persist the user message, and enqueue `execute_chat_run_task` on the `chat` queue (`201 Created`, `status: "QUEUED"`). |
| `GET` | `/api/v1/chat/runs/{run_id}` | Owner / Admin | Fetch durable run status (`QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`), typed `llm_provider` (`LLMProviderName`), model, fallback flags, index versions, and typed metrics. |
| **`GET`** | **`/api/v1/chat/runs/{run_id}/events`** | Owner / Admin | **Stream worker-published execution events over SSE from Redis Streams** (`Last-Event-ID` header or `?last_event_id=`, SSE `: heartbeat` keep-alive comments, DB terminal recovery). |
| `POST` | `/api/v1/chat/runs/{run_id}/cancel` | Owner / Admin + CSRF | Set cooperative cancellation flag in Redis and stop generation safely (saving partial response if tokens were emitted). |
| `POST` | `/api/v1/chat/runs/{run_id}/retry` | Owner / Admin + CSRF | Retry a failed/cancelled run or regenerate a completed answer reusing the original user message (`201 Created`). |
| `POST` | `/api/v1/chat/messages/{message_id}/feedback` | Viewer + CSRF | Submit or update thumbs-up / thumbs-down feedback (`rating`: `"up" \| "down"`, optional `comment`). |
| `GET` | `/api/v1/chat/configuration` | Viewer | Inspect workspace/server defaults and provider availability (`default_model` is `null` when no provider model is configured; zero secrets exposed). |
| `PATCH` | `/api/v1/chat/configuration` | Admin + CSRF | Update workspace default provider, fallback provider, model, and retrieval settings. |
| `GET` | `/api/v1/chat/providers` | Viewer | List Gemini, OpenAI, and Ollama availability (`default_model: string \| null`; zero secrets exposed). |

### 7.2 `POST /api/v1/chat/runs`
**Request (`ChatRequest`):**
```json
{
  "repository_id": "b7c9...",
  "conversation_id": "52f0...",
  "question": "Where is JWT token validation implemented?",
  "provider": "gemini",
  "retrieval_settings": {
    "mode": "hybrid_reranked",
    "top_k": 6,
    "candidate_limit": 30,
    "context_token_budget": 4500,
    "enable_graph_expansion": false,
    "response_style": "concise"
  }
}
```
*(If `conversation_id` is omitted, a new conversation is automatically created for `repository_id`. `enable_graph_expansion` activates in Stage 6 once the NetworkX graph service is available.)*

**Response `201 Created` (`ChatRunResponse`):**
```json
{
  "id": "c41d...",
  "conversation_id": "52f0...",
  "repository_id": "b7c9...",
  "workspace_id": "11ab...",
  "user_message_id": "19aa...",
  "assistant_message_id": null,
  "status": "QUEUED",
  "llm_provider": "gemini",
  "llm_model": "gemini-3.5-flash-lite",
  "events_url": "/api/v1/chat/runs/c41d.../events"
}
```

### 7.3 `GET /api/v1/chat/runs/{run_id}/events` (SSE Protocol)
- Authenticates via the `HttpOnly` session cookie (`EventSource` with `withCredentials: true`).
- Reads ordered events published to Redis Stream `chat:run:{run_id}:events`. Every application event has `event_id === <SSE id:>` (the Redis Stream ID) and a strictly monotonically increasing `sequence` per run (`1, 2, 3, ...`), so reconnecting clients send `Last-Event-ID` (or `?last_event_id=`) and receive strictly subsequent events without restarting the LLM.
- Connection keep-alives use standard SSE comment frames (`: heartbeat\n\n`) rather than application-level events so `EventSource.lastEventId` stays cleanly preserved on the last sequenced event.
- If a client connects after the run is already terminal and Redis TTL has expired, FastAPI recovers the final persisted terminal payload directly from PostgreSQL using `last_sequence + 1` (preserving monotonicity) and skips re-emission if the client already acknowledged that terminal `event_id`.
- **Provider Fallback Rule:** Fallback to a configured secondary provider happens **only before the first token is emitted**. If a provider fails mid-stream after tokens were emitted, the worker saves the partial assistant message (`is_partial: true`) and emits `event: error` (`first_token_emitted: true`, `partial_saved: true`).
- **Validated Evidence Citations:** Every citation carries a non-null `chunk_id` referencing the exact retrieved chunk, `citation_id` (`"E1"`, `"E2"`, …), and optional database `id` (absent on pre-persistence streamed `citations` events, present once persisted in `chat_citations`). Invented citation IDs (e.g., `[E99]`) are stripped automatically and recorded in audit metadata.

**Exported TypeScript Base & Discriminated Union (`frontend/src/types/chat.ts`):**
`ChatEventBase` (exported) → `ChatEvent`: `status` | `citations` | `token` | `metrics` | `done` | `cancelled` | `error`.

---

## 8. Stage 6 Interactive Architecture Graph & Graph-Enhanced RAG Endpoints

All endpoints require an authenticated `HttpOnly` cookie session, enforce workspace membership & repository isolation, and require `X-CSRF-Token` on `POST` routes. `rebuild` and `expand` are protected by Redis rate limiting.

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/v1/repos/{repository_id}/graph` | Viewer | Active published graph version, build status, revision staleness check, counts, and statistics (`GraphOverviewResponse`). |
| `GET` | `/api/v1/repos/{repository_id}/graph/nodes` | Viewer | Paginated, filtered node search (`q`, `node_type[]`, `language[]`, `file_path`, `limit`, `offset`). |
| `GET` | `/api/v1/repos/{repository_id}/graph/nodes/{node_id}` | Viewer | Full node details, incoming/outgoing incident edges, and related nodes (`GraphNodeDetailResponse`). |
| `GET` | `/api/v1/repos/{repository_id}/graph/nodes/{node_id}/neighbors` | Viewer | Bounded, cycle-safe multi-hop neighborhood traversal (`direction`, `relation_type[]`, `node_type[]`, `max_depth<=4`, `max_nodes<=200`, `min_confidence`). |
| `GET` | `/api/v1/repos/{repository_id}/graph/edges` | Viewer | Paginated edge query (`source_node_id`, `target_node_id`, `relation_type[]`, `min_confidence`, `limit`, `offset`). |
| `GET` | `/api/v1/repos/{repository_id}/graph/statistics` | Viewer | Repository-level graph counts, edge breakdown, unresolved count, duration, and active version (`GraphStatistics`). |
| `POST` | `/api/v1/repos/{repository_id}/graph/rebuild` | Member + CSRF | Enqueue asynchronous Celery `build_repository_graph_task` (`202 Accepted`; `409` if unparsed or build already active). |
| `POST` | `/api/v1/repos/{repository_id}/graph/jobs/{job_id}/cancel` | Member + CSRF | Cancel an active graph build job without disturbing the published graph version. |
| `POST` | `/api/v1/repos/{repository_id}/graph/expand` | Viewer + CSRF | Bounded graph expansion from `seed_node_ids` and/or `seed_chunk_ids` returning neighbor nodes, edges, and mapped indexed code chunks (`GraphExpansionResponse`). |

*(See [docs/architecture-graph.md](./architecture-graph.md) for full node/relationship schemas, static analysis provenance rules, and Graph-Enhanced RAG fallback semantics.)*

---

## 9. Code Change-Impact Analysis Endpoints

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `POST` | `/api/v1/repos/{repo_id}/impact` | Viewer + CSRF | Run NetworkX reverse dependency traversal and blast-radius scoring for target files/symbols. |

**Request:**
```json
{
  "target_node_keys": ["file:backend/app/core/security.py"],
  "max_depth": 3,
  "include_inferred": true,
  "include_ai_summary": true,
  "change_description": "Update refresh token verification to enforce token family revocation."
}
```

**Response `200 OK`:**
```json
{
  "analysis_disclaimer": "Impact analysis reflects static/inferred code dependencies and cannot guarantee all runtime behaviors such as dynamic reflection or runtime configuration.",
  "targets": ["file:backend/app/core/security.py"],
  "risk_level": "high",
  "risk_score": 78,
  "summary_stats": {
    "direct_dependents": 6,
    "transitive_dependents": 15,
    "static_verified_dependents": 17,
    "inferred_dependents": 4,
    "affected_test_files": 4
  },
  "impacted_nodes": [
    {
      "node_key": "file:backend/app/api/deps.py",
      "file_path": "backend/app/api/deps.py",
      "depth": 1,
      "edge_type": "imports",
      "resolution_status": "static_verified",
      "is_test_file": false,
      "pagerank": 0.081,
      "path_from_target": ["file:backend/app/core/security.py", "file:backend/app/api/deps.py"]
    }
  ],
  "affected_tests": ["backend/tests/test_auth.py"],
  "subgraph": { "nodes": [], "edges": [] },
  "ai_brief": {
    "overview": "Static dependents show `security.py` is imported directly by auth dependencies...",
    "recommended_checks": ["Run `pytest backend/tests/test_auth.py`."]
  }
}
```

---

## 10. RAG Evaluation Dashboard Endpoints

| Method | Endpoint | Role / CSRF | Purpose |
| :--- | :--- | :---: | :--- |
| `GET` | `/api/v1/repos/{repo_id}/evals/datasets` | Viewer | List evaluation datasets (`is_sample` clearly flagged). |
| `POST` | `/api/v1/repos/{repo_id}/evals/datasets` | Editor + CSRF | Create a new evaluation dataset. |
| `DELETE` | `/api/v1/evals/datasets/{dataset_id}` | Editor + CSRF | Delete a dataset and its runs. |
| `GET` | `/api/v1/evals/datasets/{dataset_id}/cases` | Viewer | List test cases in a dataset. |
| `POST` | `/api/v1/evals/datasets/{dataset_id}/cases` | Editor + CSRF | Add one or bulk-import evaluation test cases. |
| `DELETE` | `/api/v1/evals/cases/{case_id}` | Editor + CSRF | Delete a test case. |
| `POST` | `/api/v1/evals/datasets/{dataset_id}/runs` | Editor + CSRF | Enqueue an async Celery evaluation run for a chosen retrieval strategy (`vector`, `bm25`, `hybrid`, `hybrid_rerank`, `graph_enhanced`). |
| `GET` | `/api/v1/repos/{repo_id}/evals/runs` | Viewer | List evaluation runs with `result_origin` (`measured` | `sample` | `manually_reviewed`) and summary metrics for comparison. |
| `GET` | `/api/v1/evals/runs/{run_id}` | Viewer | Detailed summary + per-case results (`recall_at_5`, `precision_at_5`, `mrr`, `ndcg_at_5`, `context_precision`, `faithfulness`, `citation_accuracy`, latency, tokens, cost). |
| `PATCH` | `/api/v1/evals/results/{result_id}/review` | Editor + CSRF | Record manual human review overrides/notes and mark `result_origin = "manually_reviewed"`. |
