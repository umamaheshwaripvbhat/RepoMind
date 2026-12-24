# RepoMind — Stage 6 Architecture Graph & Graph-Enhanced RAG

> **Purpose:** Documents how RepoMind constructs versioned NetworkX architecture graphs from Stage 3 Tree-sitter AST data, persists them in PostgreSQL, explores them interactively with React Flow, and integrates bounded graph expansion into Stage 4/5 Hybrid RAG.

---

## 1. Architecture Overview

```mermaid
flowchart TB
    Stage3["Stage 3 Parsed AST Data\n(RepositoryFile, CodeSymbol, FileImport, SymbolRelationship)"]
    Disk["Redacted Non-Excluded Files\n(Static Text Only — Never Executed)"]

    subgraph Builder["Celery Worker: build_repository_graph_task (indexing queue)"]
        Parser["graph_parser.py\nTree-sitter CALLS / REFERENCES / EXPORTS"]
        Resolver["graph_resolver.py\nDeterministic Static Resolver\n(Confidence + Resolution Method)"]
        MultiDi["graph_builder.py\nnetworkx.MultiDiGraph + Validation"]
        Persist["graph_storage.py + graph_versioning.py\nBatched Persistence & Atomic Version Publish"]
    end

    PG[("PostgreSQL 16\ngraph_index_versions · graph_build_jobs\ngraph_nodes · graph_edges")]
    Redis[("Redis 7\nGraph Stats Cache · Rate Limits")]

    subgraph Consumers["Online Consumers (FastAPI)"]
        GraphAPI["Graph REST APIs\n(/api/v1/repos/{id}/graph/*)"]
        ReactFlow["Frontend Explorer\n(/repos/[repoId]/architecture · React Flow)"]
        GraphRAG["Graph-Enhanced RAG\n(graph_expansion.py -> Stage 4/5 Chat)"]
    end

    Stage3 --> MultiDi
    Disk --> Parser --> Resolver --> MultiDi
    MultiDi --> Persist --> PG
    Persist --> Redis
    PG --> GraphAPI --> ReactFlow
    PG --> GraphRAG
```

---

## 2. Node Types & Stable Identities

All nodes are stored in `networkx.MultiDiGraph` during construction and persisted in `graph_nodes` under a specific `graph_version_id`.

| `node_type` | Description |
| :--- | :--- |
| `repository` | Root repository container node. |
| `module` | Directory / package grouping containing files. |
| `file` | Non-excluded repository file (including fallback/unsupported languages at file level). |
| `class` | Class declaration extracted by Tree-sitter. |
| `function` | Top-level or nested non-class function declaration. |
| `method` | Function nested inside a class (strictly typed as `method`). |
| `interface` | TypeScript interface declaration. |
| `type` | TypeScript type alias or enum declaration. |

- **Deterministic IDs:** `node_id = "gn_" + sha256(repository_id | source_revision | node_type | qualified_name)[:24]`. Rebuilding the exact same revision reproduces identical node IDs without creating duplicates.
- **Zero Secrets:** Secret-excluded files (`RepositoryFile.is_excluded = true`, e.g., `.env`) are never added to the graph.

---

## 3. Relationship Types & Static Analysis Honesty

Because two code entities can share multiple relationships (e.g., `CONTAINS` + `DEFINES`, or `CALLS` + `REFERENCES`), RepoMind uses `networkx.MultiDiGraph`.

| `relation_type` | Typical `resolution_method` | Typical Confidence | Statically Known? |
| :--- | :--- | :---: | :--- |
| `CONTAINS` | `ast_structural` | `1.0` | Yes (AST structure) |
| `DEFINES` | `ast_structural` | `1.0` | Yes (AST ownership) |
| `IMPORTS` | `static_import_resolved` | `0.95` | Yes for relative & internal repo imports; external/missing modules increment `unresolved_relationships`. |
| `EXPORTS` | `static_export_declared` | `0.95–1.0` | Yes for JS/TS `export` and Python `__all__`. |
| `INHERITS` | `static_same_file`, `static_imported_symbol`, `inferred_unique_symbol` | `0.65–0.95` | Statically resolved when base is internal; external/ambiguous bases stay unresolved. |
| `CALLS` | `static_class_member`, `static_same_file`, `static_imported_symbol`, `inferred_unique_symbol` | `0.50–0.92` | Direct/imported/`self.` calls resolved; ambiguous multi-candidate or dynamic calls remain unresolved. |
| `REFERENCES` | `static_same_file`, `static_imported_symbol`, `inferred_unique_symbol` | `0.55–0.88` | Type annotations, return types, and decorators referencing known entities. |

### Known Limitations of Static Resolution
- Dynamic dispatch, reflection (`getattr`, `eval`, monkey patching), runtime dependency injection, and untyped object properties (`obj.run()` where `obj`'s runtime class is unknown and multiple classes implement `run()`) **cannot** be proven statically.
- RepoMind never executes repository code and never guesses among ambiguous candidates—such calls are recorded honestly in `unresolved_relationships`.

---

## 4. Persistence & Atomic Versioning

Migration `0011_stage6_architecture_graph` adds:
- `graph_index_versions` — tracks `version_key`, `source_revision` (`git:<sha>` for GitHub repos or deterministic `zip:<content-hash>` for ZIP repos), `chunk_index_version`, `graph_schema_version`, `build_status` (`BUILDING | PUBLISHED | FAILED | SUPERSEDED`), `is_active`, counts, `build_duration_ms`, and `statistics`.
- `graph_build_jobs` — Celery job lifecycle (`QUEUED`, `LOADING_PARSED_DATA`, `BUILDING_NODES`, `RESOLVING_IMPORTS`, `RESOLVING_RELATIONSHIPS`, `VALIDATING_GRAPH`, `PERSISTING_GRAPH`, `PUBLISHING_VERSION`, `COMPLETED`, `FAILED`, `CANCELLED`).
- `graph_nodes` & `graph_edges` — indexed per `graph_version_id`, `repository_id`, `workspace_id`, `node_type`, `source_node_id`, `target_node_id`, and `relation_type`.

**Atomic Publication Guarantee:** New builds write to a staging `GraphIndexVersion` (`is_active = false`). Only after validation and persistence succeed does `atomically_publish_graph_version()` flip the old version to `SUPERSEDED` and promote the new version to `PUBLISHED` (`is_active = true`) in one transaction. Failed or cancelled rebuilds never destroy the active published graph.

---

## 5. Graph-Enhanced RAG Integration

When a user toggles **"Use Architecture Graph"** (`enable_graph_expansion: true`) in `/chat`:
1. Stage 4 retrieval runs normally (`vector`, `bm25`, `hybrid`, or `hybrid_reranked`) with all metadata filters preserved.
2. `expand_retrieved_chunks_with_graph()` checks graph availability and revision/chunk-index compatibility (`unavailable` or `stale` gracefully falls back with a warning).
3. Retrieved chunks are mapped to graph seed nodes using multi-signal identity (`symbol_ids`, `file_id`, `file_path`, line span, `symbol_name`).
4. `traverse_neighborhood()` runs bounded, cycle-safe multi-hop BFS (capped by `GRAPH_MAX_ALLOWED_DEPTH`, `GRAPH_MAX_ALLOWED_NODES`, `GRAPH_MAX_ALLOWED_EXPANDED_CHUNKS`).
5. Neighbor nodes map back to real indexed `CodeChunk` rows (deduplicated by `chunk_id`, never citing raw graph nodes, and never fabricating cosine/BM25 scores—`dense_score`/`bm25_score`/`rrf_score`/`rerank_score` remain `null` on graph-only chunks).
6. Context assembly enforces the existing token budget and secret redaction, then sends grounded `[E1]`…`[En]` context to the configured LLM adapter.
7. Backward-compatible graph metrics (`original_retrieved_chunk_count`, `graph_expanded_chunk_count`, `graph_traversal_latency_ms`, `graph_nodes_visited`, `graph_edges_traversed`, `graph_expansion_status`, `graph_version_used`, `graph_warnings`) are persisted on `chat_run_metrics` and displayed in the chat UI.

---

## 6. Rebuilding & Testing

- **Rebuild via UI:** Open `/repos/[repoId]/architecture` and click **Build Graph** or **Rebuild Graph** (requires `MEMBER` role or higher).
- **Rebuild via API:** `POST /api/v1/repos/{repository_id}/graph/rebuild` with `X-CSRF-Token` header and optional `{"force_rebuild": true}`.
- **Run Stage 6 Backend Tests:**
  ```bash
  cd backend
  ./.venv/bin/ruff check .
  ./.venv/bin/pytest -v tests/test_stage6_architecture_graph_and_rag.py
  ```
- **Run Frontend Verification:**
  ```bash
  cd frontend
  npm run typecheck && npm run lint && npm test && npm run build
  ```
