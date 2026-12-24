# RepoMind — Database Design

> **Engine:** PostgreSQL 16 with `pgvector` extension (`CREATE EXTENSION IF NOT EXISTS vector;`)
> **ORM & Migrations:** SQLAlchemy 2.0 + Alembic
> **Primary Keys:** UUIDv4 (`uuid`) across all domain tables to avoid enumerable sequential IDs.
> **Lexical Search Policy:** `bm25s` is our single primary lexical search engine (persisted per repository on the workspace volume). We intentionally do **not** maintain a duplicate PostgreSQL `tsvector` / GIN lexical index on `code_chunks`.

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ refresh_sessions : has
    users ||--o{ authentication_audit_events : logs
    users ||--o{ workspace_members : belongs_to
    workspaces ||--o{ workspace_members : grants_access
    workspaces ||--o{ repositories : owns
    workspaces ||--o{ chat_sessions : scopes
    workspaces ||--o{ eval_datasets : organizes

    repositories ||--o{ indexing_jobs : tracks
    repositories ||--o{ repository_files : contains
    repositories ||--o{ secret_scan_findings : flags
    repositories ||--o{ code_symbols : extracts
    repositories ||--o{ code_chunks : indexes
    repositories ||--o{ file_imports : imports
    repositories ||--o{ symbol_relationships : relates
    repositories ||--o{ parsing_job_metadata : summarizes
    repositories ||--o{ graph_nodes : defines
    repositories ||--o{ graph_edges : connects
    repositories ||--o{ chat_sessions : grounds
    repositories ||--o{ eval_datasets : tests
    repositories ||--o{ eval_runs : measures

    repository_files ||--o{ code_chunks : splits_into
    repository_files ||--o{ graph_nodes : maps_to

    graph_nodes ||--o{ graph_edges : source
    graph_nodes ||--o{ graph_edges : target

    chat_sessions ||--o{ chat_messages : contains
    chat_sessions ||--o{ chat_runs : executes
    chat_runs ||--o| chat_messages : user_prompt
    chat_runs ||--o| chat_messages : assistant_reply
    chat_messages ||--o{ message_citations : cites
    code_chunks ||--o{ message_citations : referenced_by

    eval_datasets ||--o{ eval_cases : holds
    eval_datasets ||--o{ eval_runs : evaluated_by
    eval_runs ||--o{ eval_results : produces
    eval_cases ||--o{ eval_results : scored_in
```

---

## 2. Table Specifications

### 2.1 Authentication, Users & Workspaces

#### `users`
Stores user accounts and optional encrypted GitHub credentials.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK, default `gen_random_uuid()` | Unique user ID |
| `email` | `VARCHAR(255)` | UNIQUE, NOT NULL | Lowercased user email |
| `full_name` | `VARCHAR(120)` | NOT NULL | Display name |
| `password_hash` | `TEXT` | NOT NULL | Argon2id password hash |
| `github_pat_encrypted` | `TEXT` | NULL | Fernet authenticated encrypted GitHub PAT (never returned in API or sent to LLM) |
| `github_connection_status` | `VARCHAR(20)` | NOT NULL, default `'not_connected'` | `'not_connected'`, `'connected'`, or `'expired'` (compatible with PAT, OAuth, and GitHub App) |
| `terms_accepted_at` | `TIMESTAMPTZ` | NOT NULL | Timestamp when user accepted Terms of Service |
| `is_active` | `BOOLEAN` | NOT NULL, default `TRUE` | Account status |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Last updated timestamp |

#### `refresh_sessions`
Enables refresh-token rotation, token-family reuse detection, multi-device session listing, and immediate revocation on logout or logout-all.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Session ID |
| `user_id` | `UUID` | FK → `users.id` ON DELETE CASCADE, INDEX | Session owner |
| `token_family_id` | `UUID` | NOT NULL, INDEX | Groups rotated tokens so replay revokes the whole family |
| `token_hash` | `VARCHAR(64)` | UNIQUE, NOT NULL | SHA-256 hash of opaque refresh token (never plaintext) |
| `remember_me` | `BOOLEAN` | NOT NULL, default `FALSE` | Extends refresh TTL (`24h` default vs `14d` remembered) |
| `user_agent` | `VARCHAR(255)` | NULL | Client User-Agent snapshot |
| `ip_address` | `VARCHAR(64)` | NULL | Client IP snapshot |
| `expires_at` | `TIMESTAMPTZ` | NOT NULL | Expiration time |
| `last_used_at` | `TIMESTAMPTZ` | NULL | Last rotation/use timestamp |
| `revoked_at` | `TIMESTAMPTZ` | NULL | Non-null if rotated, logged out, or revoked |
| `revoked_reason` | `VARCHAR(40)` | NULL | `'rotated'`, `'logout'`, `'logout_all'`, `'reuse_detected'`, `'password_change'`, `'expired'` |
| `replaced_by_session_id` | `UUID` | FK → `refresh_sessions.id` ON DELETE SET NULL, NULL | Next session in rotation chain |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Issued timestamp |

#### `authentication_audit_events`
Append-only security audit log recording registration, logins, failures, token rotations, reuse detection, logouts, and workspace lifecycle events.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Audit event ID |
| `user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, INDEX, NULL | Associated user (null for unknown-email login attempts) |
| `email` | `VARCHAR(255)` | INDEX, NULL | Normalized email address |
| `event_type` | `VARCHAR(50)` | INDEX, NOT NULL | e.g., `'register'`, `'login_success'`, `'login_failed'`, `'token_refresh'`, `'token_reuse_detected'`, `'logout'`, `'logout_all'`, `'password_changed'` |
| `ip_address` | `VARCHAR(64)` | NULL | Caller IP |
| `user_agent` | `VARCHAR(255)` | NULL | Caller User-Agent |
| `details` | `JSONB` | NOT NULL, default `'{}'` | Non-secret structured context |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Event timestamp |

#### `workspaces`
Security boundary for workspace-based access control. A personal default workspace (`is_personal = TRUE`) is created automatically for every registered user.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Workspace ID |
| `name` | `VARCHAR(120)` | NOT NULL | Workspace display name |
| `slug` | `VARCHAR(140)` | UNIQUE, NOT NULL | URL-safe unique identifier |
| `owner_user_id` | `UUID` | FK → `users.id` ON DELETE CASCADE, INDEX | Primary owner |
| `is_personal` | `BOOLEAN` | NOT NULL, default `FALSE` | True for user's protected personal default workspace |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Updated time |

#### `workspace_members`
Maps users to workspaces with 4-tier role-based permissions (`owner`, `admin`, `member`, `viewer`).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Membership ID |
| `workspace_id` | `UUID` | FK → `workspaces.id` ON DELETE CASCADE, INDEX | Workspace |
| `user_id` | `UUID` | FK → `users.id` ON DELETE CASCADE, INDEX | Member |
| `role` | `VARCHAR(20)` | NOT NULL, default `'member'` | `'owner'`, `'admin'`, `'member'`, or `'viewer'` |
| `invited_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | Inviting user |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Joined timestamp |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Role updated timestamp |

**Unique Constraint:** `UNIQUE (workspace_id, user_id)`

---

### 2.2 Repositories & Background Jobs

#### `repositories`
Represents a connected GitHub repo or uploaded ZIP project inside a workspace.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Repository ID |
| `workspace_id` | `UUID` | FK → `workspaces.id` ON DELETE CASCADE, INDEX | Owning workspace (RBAC boundary) |
| `created_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | User who added the repo |
| `name` | `VARCHAR(150)` | NOT NULL | Display name (e.g., `owner/repo` or archive name) |
| `source_type` | `VARCHAR(20)` | NOT NULL | `'github'` or `'zip'` |
| `source_url` | `TEXT` | NULL | Validated HTTPS GitHub URL (if `source_type='github'`) |
| `branch` | `VARCHAR(100)` | NOT NULL, default `'main'` | Indexed branch name (or `'upload'` for ZIP) |
| `commit_sha` | `VARCHAR(64)` | NULL | Last indexed commit SHA (or archive SHA-256) |
| `storage_path` | `TEXT` | NOT NULL | Workspace disk path `/data/repos/{id}` |
| `bm25_index_path` | `TEXT` | NULL | Atomically published `bm25s` index dir `/data/repos/{id}/bm25s/{version}` |
| `bm25_index_version` | `VARCHAR(64)` | NULL | Monotonic/UUID version tag of active published `bm25s` index |
| `bm25_commit_sha` | `VARCHAR(64)` | NULL | Commit/archive SHA the published `bm25s` index was built from |
| `bm25_tokenizer_config` | `JSONB` | NOT NULL, default `'{}'` | Exact tokenizer settings (`version`, `split_camel_case`, `split_snake_case`, `lowercase`, `preserve_identifiers`) |
| `status` | `VARCHAR(30)` | NOT NULL, default `'pending'` | `'pending'`, `'indexing'`, `'ready'`, `'failed'`, `'reindex_required'` |
| `embedding_model` | `VARCHAR(120)` | NULL | e.g., `BAAI/bge-small-en-v1.5` |
| `embedding_model_version` | `VARCHAR(64)` | NULL | Model revision / snapshot tag (e.g., `v1.5`) |
| `embedding_dim` | `INTEGER` | NULL | Vector dimension (initial: `384`) |
| `file_count` | `INTEGER` | NOT NULL, default `0` | Total indexed source files |
| `chunk_count` | `INTEGER` | NOT NULL, default `0` | Total indexed code chunks |
| `secrets_redacted_count` | `INTEGER` | NOT NULL, default `0` | Count of detected secrets redacted before indexing |
| `language_stats` | `JSONB` | NOT NULL, default `'{}'` | e.g., `{"python": 42, "typescript": 35, "javascript": 12}` |
| `last_indexed_at` | `TIMESTAMPTZ` | NULL | Last successful indexing completion |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Updated time |

#### `indexing_jobs`
Tracks Celery asynchronous execution states, retries, idempotency, cancellation, and live progress via Redis Streams (`job:events:{job_id}`).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Job ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Target repo |
| `workspace_id` | `UUID` | FK → `workspaces.id` ON DELETE CASCADE, INDEX | Workspace RBAC boundary |
| `triggered_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | Triggering user |
| `celery_task_id` | `VARCHAR(155)` | NULL, INDEX | Celery task UUID |
| `idempotency_key` | `VARCHAR(120)` | UNIQUE, NULL | Prevents duplicate concurrent dispatches |
| `state` | `VARCHAR(30)` | NOT NULL, default `'QUEUED'` | `'QUEUED'`, `'FETCHING'`, `'EXTRACTING'`, `'SCANNING'`, `'PARSING'`, `'CHUNKING'`, `'EMBEDDING'`, `'BM25_INDEXING'`, `'FAILED'`, `'CANCELLED'`, `'COMPLETED'` (`TERMINAL_JOB_STATES = {'COMPLETED', 'FAILED', 'CANCELLED'}`) |
| `progress_pct` | `INTEGER` | NOT NULL, default `0` | `0` to `100` |
| `files_discovered` | `INTEGER` | NOT NULL, default `0` | Discovered files counter |
| `files_scanned` | `INTEGER` | NOT NULL, default `0` | Scanned files counter |
| `retry_count` | `INTEGER` | NOT NULL, default `0` | Number of retries executed |
| `max_retries` | `INTEGER` | NOT NULL, default `2` | Maximum automatic transient retries |
| `error_code` | `VARCHAR(60)` | NULL | Machine-readable error code |
| `error_message` | `TEXT` | NULL | Sanitized user-facing failure reason |
| `metadata` | `JSONB` | NOT NULL, default `'{}'` | Non-secret execution details (e.g., `gitleaks_used`) |
| `started_at` | `TIMESTAMPTZ` | NULL | Worker start timestamp |
| `completed_at` | `TIMESTAMPTZ` | NULL | Completion/failure timestamp |
| `cancelled_at` | `TIMESTAMPTZ` | NULL | Cancellation timestamp |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Queued timestamp |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Last updated timestamp |

#### `secret_scan_findings`
Stores **only safe finding metadata and SHA-256 fingerprints** from Gitleaks and built-in secret rules—never plaintext secret values.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Finding ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Target repo |
| `job_id` | `UUID` | FK → `indexing_jobs.id` ON DELETE CASCADE, INDEX | Scan job |
| `file_path` | `TEXT` | NOT NULL | Relative path |
| `line_number` | `INTEGER` | NOT NULL | 1-indexed line number |
| `rule_id` | `VARCHAR(80)` | NOT NULL | Scanner rule ID (e.g., `aws-access-key-id`, `sensitive-file-excluded`) |
| `category` | `VARCHAR(50)` | NOT NULL | `api_key`, `password`, `access_token`, `private_key`, `database_credential`, `cloud_credential`, `env_secret` |
| `severity` | `VARCHAR(20)` | NOT NULL | `'critical'`, `'high'`, `'medium'`, `'low'`, `'info'` |
| `scanner` | `VARCHAR(30)` | NOT NULL | `'gitleaks'` or `'builtin_scanner'` |
| `secret_fingerprint` | `VARCHAR(64)` | NOT NULL | Keyed, non-reversible HMAC-SHA256 fingerprint (never raw secret) |
| `redacted_preview` | `VARCHAR(160)` | NOT NULL | Safe non-plaintext-derived label (`Line N: [REDACTED_SECRET] (rule_id)`) |
| `action_taken` | `VARCHAR(30)` | NOT NULL | `'excluded'`, `'redacted'`, `'ignored'`, or `'review_required'` |
| `remediation` | `TEXT` | NOT NULL | Owner remediation guidance |
| `is_false_positive` | `BOOLEAN` | NOT NULL, default `FALSE` | False-positive review flag |
| `false_positive_reason` | `VARCHAR(255)` | NULL | Optional reviewer rationale |
| `reviewed_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | Reviewing admin/owner |
| `reviewed_at` | `TIMESTAMPTZ` | NULL | Review timestamp |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Detected timestamp |

---

### 2.3 Source Files & Vectorized Code Chunks

#### `repository_files`
Catalog of every parsed/indexed file inside a repository.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | File ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE | Parent repo |
| `file_path` | `TEXT` | NOT NULL | Relative path inside repo (e.g., `src/auth/jwt.py`) |
| `branch` | `VARCHAR(100)` | NOT NULL, default `'main'` | Indexed branch |
| `language` | `VARCHAR(40)` | NOT NULL | Detected language (`python`, `typescript`, `javascript`, `markdown`, etc.) |
| `parser_type` | `VARCHAR(30)` | NOT NULL, default `'none'` | `'tree_sitter'`, `'fallback'`, or `'none'` |
| `parse_status` | `VARCHAR(30)` | NOT NULL, default `'pending'` | `'pending'`, `'parsed'`, `'partial'`, `'failed'`, or `'skipped'` |
| `content_hash` | `VARCHAR(64)` | NOT NULL | SHA-256 hash of sanitized content |
| `line_count` | `INTEGER` | NOT NULL, default `0` | Total lines in file |
| `byte_size` | `INTEGER` | NOT NULL, default `0` | File size in bytes |
| `secrets_redacted_count` | `INTEGER` | NOT NULL, default `0` | Number of secret patterns masked in this file |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Indexed time |

**Unique Constraint:** `UNIQUE (repository_id, branch, file_path)`

#### `code_symbols`
Structured AST symbols extracted by Tree-sitter (Python, JavaScript, TypeScript/TSX) with consistent **1-based inclusive** line and column coordinates and parent-child linkage.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Symbol ID |
| `workspace_id` | `UUID` | FK → `workspaces.id` ON DELETE CASCADE, INDEX | Workspace RBAC boundary |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Parent repo |
| `file_id` | `UUID` | FK → `repository_files.id` ON DELETE CASCADE, INDEX | Source file |
| `symbol_id` | `UUID` | FK → `code_symbols.id` ON DELETE SET NULL, NULL | Primary linked AST symbol |
| `symbol_ids` | `JSONB` | NOT NULL, default `'[]'` | Ordered list of all AST symbol UUIDs contained in this chunk (`CodeChunkItem.symbol_ids`) |
| `index_version` | `VARCHAR(64)` | NOT NULL, INDEX | Parsing index version |
| `file_path` | `TEXT` | NOT NULL | Relative path |
| `symbol_name` | `VARCHAR(255)` | NOT NULL | Short symbol name |
| `qualified_name` | `VARCHAR(512)` | NOT NULL | Qualified name (e.g., `AuthService.login`) |
| `symbol_type` | `VARCHAR(40)` | NOT NULL | `'function'`, `'class'`, `'method'`, `'interface'`, `'type'`, `'enum'`, `'property'`, `'module'` |
| `language` | `VARCHAR(40)` | NOT NULL | `'python'`, `'javascript'`, `'typescript'` |
| `parent_symbol_id` | `UUID` | FK → `code_symbols.id` ON DELETE SET NULL, NULL | Enclosing class/function |
| `start_line` / `end_line` | `INTEGER` | NOT NULL | 1-based inclusive source line range |
| `start_column` / `end_column` | `INTEGER` | NOT NULL | 1-based inclusive Unicode character column range |
| `start_byte` / `end_byte` | `INTEGER` | NOT NULL | Byte offsets in sanitized file |
| `signature` | `TEXT` | NOT NULL | Source declaration signature |
| `parameters` | `JSONB` | NOT NULL, default `'[]'` | Extracted parameter list |
| `docstring` | `TEXT` | NULL | Leading docstring / JSDoc |
| `is_exported` | `BOOLEAN` | NOT NULL, default `FALSE` | Export visibility |
| `content_hash` | `VARCHAR(64)` | NOT NULL | SHA-256 hash of symbol source |

#### `file_imports`
Static `import`, `from ... import`, ES `import`, `export ... from`, and CommonJS `require` declarations extracted per file.

#### `symbol_relationships`
Static symbol relationships (`inherits`, `implements`, `defines_method`, `defines_nested`) tagged with `resolution_status` (`static_verified`, `inferred`, `unresolved`).

#### `parsing_job_metadata`
Per-parsing-run summary counters (`files_parsed_ast`, `files_fallback_chunked`, `files_with_errors`, `symbols_extracted`, `chunks_created`, `imports_extracted`) and non-fatal `parsing_errors` log.

#### `code_chunks`
Core RAG table storing AST-aware and fallback chunks, versioned by `index_version`, with deduplication constraint `UNIQUE (repository_id, index_version, file_path, start_line, end_line, content_hash)`. Stage 4 adds `VECTOR(384)` embeddings, `embedding_text_hash` (duplicate embedding prevention), `vector_index_version`, and the HNSW cosine index (`idx_code_chunks_embedding_hnsw`).

> **Index Version Separation on `repositories`:**
> - `current_index_version` — Active Stage 3 AST & chunk snapshot version (`code_symbols`, `code_chunks`, `file_imports`, `symbol_relationships`).
> - `vector_index_version` — Active Stage 4 dense embedding build over `current_index_version`, bound to `(embedding_model, embedding_model_version, embedding_dim)`.
> - `bm25_index_version` — Active Stage 4 atomically published `bm25s` lexical index directory, bound to `bm25_commit_sha`, `current_index_version`, and `bm25_tokenizer_config`.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Chunk ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Parent repo |
| `file_id` | `UUID` | FK → `repository_files.id` ON DELETE CASCADE, INDEX | Source file |
| `symbol_id` | `UUID` | FK → `code_symbols.id` ON DELETE SET NULL, NULL | Primary linked AST symbol |
| `symbol_ids` | `JSONB` | NOT NULL, default `'[]'` | Ordered list of all AST symbol UUIDs contained in this chunk (`CodeChunkItem.symbol_ids`) |
| `file_path` | `TEXT` | NOT NULL | Relative path (supports file/prefix metadata filtering) |
| `branch` | `VARCHAR(100)` | NOT NULL, default `'main'` | Branch name (supports branch metadata filtering) |
| `language` | `VARCHAR(40)` | NOT NULL | Language (supports language metadata filtering) |
| `chunk_type` | `VARCHAR(40)` | NOT NULL | `'function'`, `'method'`, `'class'`, `'class_header'`, `'interface'`, `'module_header'`, `'text_block'` |
| `symbol_name` | `VARCHAR(255)` | NULL | Extracted symbol (e.g., `decode_access_token`) |
| `parent_symbol` | `VARCHAR(255)` | NULL | Enclosing class/module (e.g., `AuthService`) |
| `start_line` | `INTEGER` | NOT NULL | 1-indexed start line in file |
| `end_line` | `INTEGER` | NOT NULL | 1-indexed end line in file |
| `content` | `TEXT` | NOT NULL | Secret-redacted source code snippet for display & citation |
| `embedding_text` | `TEXT` | NOT NULL | Context-enriched text fed to `BAAI/bge-small-en-v1.5` & `bm25s` |
| `content_hash` | `VARCHAR(64)` | NOT NULL | Used for context deduplication |
| `token_count` | `INTEGER` | NOT NULL | Approximate token length for context-window budgeting |
| `embedding` | `VECTOR(384)` | NULL | Dense vector from `BAAI/bge-small-en-v1.5` (384-dim) |
| `contains_redacted_secrets` | `BOOLEAN` | NOT NULL, default `FALSE` | True if any credential pattern was scrubbed from this chunk |
| `metadata` | `JSONB` | NOT NULL, default `'{}'` | Docstring, decorators, signature, extracted references |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |

**Indexes on `code_chunks`:**
```sql
-- Fast dense similarity search using HNSW (Cosine Distance)
CREATE INDEX idx_code_chunks_embedding_hnsw
    ON code_chunks
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Fast metadata filtering by repository, branch, language, and file_path
CREATE INDEX idx_code_chunks_repo_branch_lang
    ON code_chunks (repository_id, branch, language);

CREATE INDEX idx_code_chunks_repo_file
    ON code_chunks (repository_id, file_path);
```

> **Note:** If a user changes `EMBEDDING_MODEL` to a model with a different vector dimension in the future, an explicit Alembic migration updates `VECTOR(N)` and marks existing repositories `status = 'reindex_required'`.

---

### 2.4 Architecture & Dependency Graph (NetworkX-Backed)

#### `graph_nodes`
Represents files, classes, functions/methods, or external modules in the repository dependency graph.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Node ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Parent repo |
| `file_id` | `UUID` | FK → `repository_files.id` ON DELETE SET NULL, NULL | Associated source file |
| `node_key` | `TEXT` | NOT NULL | Canonical key (e.g., `file:src/auth.py`, `symbol:src/auth.py::AuthService.login`, `ext:fastapi`) |
| `label` | `VARCHAR(255)` | NOT NULL | Short display label |
| `node_type` | `VARCHAR(30)` | NOT NULL | `'file'`, `'class'`, `'function'`, `'method'`, `'external'` |
| `file_path` | `TEXT` | NULL | Relative file path (null for external packages) |
| `symbol_name` | `VARCHAR(255)` | NULL | Symbol name for class/function/method nodes |
| `start_line` | `INTEGER` | NULL | Start line for symbol nodes |
| `end_line` | `INTEGER` | NULL | End line for symbol nodes |
| `directory` | `TEXT` | NULL | Folder path for visual grouping |
| `language` | `VARCHAR(40)` | NULL | Language badge |
| `in_degree` | `INTEGER` | NOT NULL, default `0` | Number of incoming dependency edges |
| `out_degree` | `INTEGER` | NOT NULL, default `0` | Number of outgoing dependency edges |
| `pagerank` | `DOUBLE PRECISION` | NOT NULL, default `0.0` | NetworkX PageRank centrality |
| `is_in_cycle` | `BOOLEAN` | NOT NULL, default `FALSE` | True if part of a detected circular dependency |
| `metadata` | `JSONB` | NOT NULL, default `'{}'` | Exported symbols, line count, layer hints |

**Unique Constraint:** `UNIQUE (repository_id, node_key)`

#### `graph_edges`
Directed static/inferred relationships (`source` depends on / defines / calls `target`).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Edge ID |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Parent repo |
| `source_node_id` | `UUID` | FK → `graph_nodes.id` ON DELETE CASCADE, INDEX | Origin node |
| `target_node_id` | `UUID` | FK → `graph_nodes.id` ON DELETE CASCADE, INDEX | Target node |
| `edge_type` | `VARCHAR(30)` | NOT NULL | `'imports'`, `'calls'`, `'inherits'`, `'implements'`, `'defines'` |
| `resolution_status` | `VARCHAR(30)` | NOT NULL | `'static_verified'`, `'inferred'`, or `'unresolved'` |
| `confidence` | `DOUBLE PRECISION` | NOT NULL, default `1.0` | `1.0` for statically resolved imports/definitions; `< 1.0` for heuristic/inferred calls |
| `weight` | `INTEGER` | NOT NULL, default `1` | Reference count |
| `source_line` | `INTEGER` | NULL | Source line where relationship appears |
| `metadata` | `JSONB` | NOT NULL, default `'{}'` | Imported symbol names, raw call expression, resolution rationale |

**Unique Constraint:** `UNIQUE (repository_id, source_node_id, target_node_id, edge_type)`

---

### 2.5 Stage 5 AI Chat, Durable Runs, Citations, Metrics, Feedback & Settings (`0009_stage5_chat_and_citations`)

- **`conversations`:** Repository-scoped conversations owned by `(workspace_id, repository_id, user_id)` with `title`, rolling `summary` (for bounded follow-up history), `message_count`, `last_message_at`, and timestamps.
- **`chat_runs`:** Durable Celery-executed runs (`status`: `'QUEUED'`, `'RUNNING'`, `'COMPLETED'`, `'FAILED'`, `'CANCELLED'`), `trace_id`, internal `celery_task_id`, `llm_provider`, `llm_model`, `fallback_used`, `fallback_from_provider`, `first_token_emitted`, `retrieval_config` (JSONB), `assembled_context_metadata` (JSONB audit log), exact repository index version snapshot (`commit_sha`, `chunk_index_version`, `vector_index_version`, `bm25_index_version`), error metadata, `retry_count`, and lifecycle timestamps (`started_at`, `heartbeat_at`, `completed_at`, `cancelled_at`).
- **`chat_messages`:** Persisted `user` / `assistant` / `system` messages linked to `conversation_id`, `workspace_id`, `repository_id`, and `run_id`, with `is_partial` flag for safely saved cancelled or mid-stream interrupted responses.
- **`chat_citations`:** Backend-validated source citations mapping `[E1]`, `[E2]`, ... to ground-truth `chunk_id`, `repository_id`, `file_id`, `file_path`, `symbol_name`, `language`, 1-based inclusive `start_line`/`end_line`, redacted `snippet`, `commit_sha`, `chunk_index_version`, `rank`, and `is_referenced_in_answer`.
- **`chat_run_event_metadata`:** Tracks Redis Stream key (`chat:run:{run_id}:events`), `last_sequence`, `last_stream_id`, `total_events_published`, and `last_event_type` for replay and diagnostics.
- **`chat_run_metrics`:** Measured retrieval/generation/total latencies (ms), `retrieved_chunk_count`, `context_chunk_count`, `input_tokens`/`output_tokens`/`total_tokens` (`usage_source`: `'provider_reported' | 'unavailable'`—never fabricated), configurable `estimated_cost_usd` (`NULL` unless `LLM_PRICING_JSON` and provider tokens exist), and `provider_error_count`.
- **`chat_feedback`:** Per-user thumbs-up/down feedback (`rating`: `'up' | 'down'`, optional `comment`) with `UNIQUE (message_id, user_id)`.
- **`workspace_chat_settings`:** Admin/Owner configurable default provider, fallback provider, default model, and default retrieval settings per workspace (zero secrets stored).

---

### 2.6 RAG Evaluation Dashboard

#### `eval_datasets`
Named evaluation benchmarks attached to a repository and workspace.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Dataset ID |
| `workspace_id` | `UUID` | FK → `workspaces.id` ON DELETE CASCADE, INDEX | Workspace boundary |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Repo under test |
| `created_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | Creator |
| `name` | `VARCHAR(150)` | NOT NULL | Dataset name |
| `description` | `TEXT` | NULL | Purpose |
| `is_sample` | `BOOLEAN` | NOT NULL, default `FALSE` | Explicitly badges bundled sample datasets |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |

#### `eval_cases`
Individual test queries and ground-truth expectations.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Test case ID |
| `dataset_id` | `UUID` | FK → `eval_datasets.id` ON DELETE CASCADE, INDEX | Parent dataset |
| `question` | `TEXT` | NOT NULL | Developer question |
| `expected_files` | `JSONB` | NOT NULL, default `'[]'` | Ordered/weighted list of expected file paths (for Recall@5, Precision@5, MRR, nDCG@5) |
| `expected_symbols` | `JSONB` | NOT NULL, default `'[]'` | Optional expected symbols |
| `reference_answer` | `TEXT` | NULL | Optional human reference answer |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |

#### `eval_runs`
Execution record comparing any of the 5 retrieval strategies, with explicit result provenance.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Run ID |
| `dataset_id` | `UUID` | FK → `eval_datasets.id` ON DELETE CASCADE, INDEX | Dataset |
| `repository_id` | `UUID` | FK → `repositories.id` ON DELETE CASCADE, INDEX | Repository |
| `celery_task_id` | `VARCHAR(155)` | NULL | Worker task ID |
| `status` | `VARCHAR(30)` | NOT NULL, default `'queued'` | `'queued'`, `'running'`, `'completed'`, `'failed'` |
| `result_origin` | `VARCHAR(30)` | NOT NULL, default `'measured'` | `'measured'`, `'sample'`, or `'manually_reviewed'` (never fabricated) |
| `config` | `JSONB` | NOT NULL | `{"retrieval_mode": "graph_enhanced", "top_k": 5, "llm_provider": "gemini", "llm_model": "...", "use_llm_judge": true}` |
| `summary_metrics` | `JSONB` | NOT NULL, default `'{}'` | Aggregated `recall_at_5`, `precision_at_5`, `mrr`, `ndcg_at_5`, `context_precision`, `faithfulness`, `citation_accuracy`, `avg_retrieval_latency_ms`, `p95_retrieval_latency_ms`, `total_tokens`, `avg_cost_per_query_usd` |
| `error_message` | `TEXT` | NULL | Failure detail if failed |
| `started_at` | `TIMESTAMPTZ` | NULL | Start time |
| `completed_at` | `TIMESTAMPTZ` | NULL | Completion time |
| `created_at` | `TIMESTAMPTZ` | NOT NULL, default `now()` | Created time |

#### `eval_results`
Per-question detailed scores, cost, latency, and optional human audit overrides.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | PK | Result ID |
| `run_id` | `UUID` | FK → `eval_runs.id` ON DELETE CASCADE, INDEX | Parent run |
| `case_id` | `UUID` | FK → `eval_cases.id` ON DELETE CASCADE, INDEX | Test case |
| `result_origin` | `VARCHAR(30)` | NOT NULL, default `'measured'` | `'measured'`, `'sample'`, or `'manually_reviewed'` |
| `generated_answer` | `TEXT` | NULL | LLM answer produced |
| `retrieved_items` | `JSONB` | NOT NULL, default `'[]'` | Ordered list of `{file_path, symbol_name, source_stage, score}` |
| `recall_at_5` | `DOUBLE PRECISION` | NULL | Fraction of `expected_files` found in top 5 |
| `precision_at_5` | `DOUBLE PRECISION` | NULL | Fraction of top 5 retrieved files that match `expected_files` |
| `mrr` | `DOUBLE PRECISION` | NULL | Reciprocal rank of first relevant file |
| `ndcg_at_5` | `DOUBLE PRECISION` | NULL | Normalized Discounted Cumulative Gain @ 5 |
| `context_precision` | `DOUBLE PRECISION` | NULL | Weighted precision emphasizing higher ranks of relevant chunks |
| `faithfulness` | `DOUBLE PRECISION` | NULL | `0.0–1.0` groundedness score (LLM judge or manual review) |
| `citation_accuracy` | `DOUBLE PRECISION` | NULL | `0.0–1.0` valid citation-to-context ratio |
| `retrieval_latency_ms` | `INTEGER` | NULL | Retrieval + rerank + graph expansion latency |
| `total_latency_ms` | `INTEGER` | NULL | End-to-end query latency |
| `prompt_tokens` | `INTEGER` | NULL | Prompt tokens consumed |
| `completion_tokens` | `INTEGER` | NULL | Output tokens consumed |
| `estimated_cost_usd` | `NUMERIC(10, 6)` | NULL | Estimated USD cost for this query |
| `judge_reasoning` | `TEXT` | NULL | Short explanation from judge model |
| `reviewed_by_user_id` | `UUID` | FK → `users.id` ON DELETE SET NULL, NULL | Reviewer if manually verified |
| `review_notes` | `TEXT` | NULL | Human audit notes |
| `reviewed_at` | `TIMESTAMPTZ` | NULL | Manual review timestamp |

---

## 3. Data Lifecycle & Consistency Rules

1. **Embedding Model Consistency Guard:** Every `repositories` record stores `embedding_model`, `embedding_model_version`, and `embedding_dim`. On startup or query time, if a repository's `embedding_model` or `embedding_model_version` differs from the active system configuration, semantic queries return `409 EMBEDDING_MODEL_MISMATCH` and the dashboard prompts the user to **Re-index**.
2. **Cascading Cleanup:** Deleting a workspace or repository cascades cleanly across all PostgreSQL tables (`files`, `chunks`, `graph_nodes`, `graph_edges`, `chat_sessions`, `chat_runs`, `eval_datasets`, `eval_runs`) and triggers a Celery cleanup task to delete `/data/repos/{repo_id}` (including cloned files and `bm25s` index artifacts).
3. **Atomic Re-Indexing & Versioned BM25 Publishing:** Re-indexing writes replacement chunks and graph records inside a clean transaction. Every new `bm25s` index is built in a temporary staging directory (`/data/repos/{repo_id}/bm25s/.staging-{version}/`) along with a `manifest.json` (`commit_sha`, `index_version`, `tokenizer_config`), verified completely, moved into its immutable versioned directory (`/data/repos/{repo_id}/bm25s/{version}/`), and atomically activated by updating `repositories.bm25_index_version` / `bm25_index_path` in the DB commit. A working BM25 index is **never** overwritten by a partial build.
