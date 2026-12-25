# RepoMind — Advanced RAG Pipeline Design

> **Purpose of this Document:** A beginner-friendly, end-to-end engineering blueprint of RepoMind's Advanced RAG architecture—explaining *why* naive RAG breaks on source code and *how* each stage of our pipeline works together.

---

## 1. Why Naive RAG Fails on Source Code

A basic ("naive") RAG system fails on codebases for five well-known reasons:

1. **Broken code boundaries:** Cutting text every 500 characters slices functions and classes in half.
2. **Missed exact identifiers:** Vector embeddings understand concepts (*"token validation"*), but often blur exact identifiers like `rotate_refresh_token` or `ERR_CSRF_INVALID`.
3. **Noisy top-K candidates:** Fast vector search returns *loosely* related snippets that crowd out the single exact function that answers the question.
4. **Missing architectural context:** Even when the right function is found, it may call a helper or inherit from a base class defined in another file.
5. **Unmeasured quality:** Without objective metrics (`Recall@5`, `nDCG@5`, `Faithfulness`, cost, latency), you cannot know whether a RAG change actually helped.

RepoMind solves all five with a **7-Stage Advanced RAG & Graph Pipeline**:

```mermaid
flowchart LR
    subgraph Offline["Offline Indexing Pipeline (Celery Worker)"]
        A["1. Filter Files &\nSecret Redaction"] --> B["2. Tree-sitter AST\n(Python / JS / TS)"]
        B --> C["3. AST-Aware\nChunking + Metadata"]
        C --> D1["4a. Dense Vectors\nBAAI/bge-small-en-v1.5\n-> pgvector HNSW (384d)"]
        C --> D2["4b. Primary Lexical Index\nbm25s (Code Tokenizer)\n-> Persisted Volume"]
        B --> D3["4c. Dependency Graph\nNetworkX (Static vs\nInferred vs Unresolved)"]
    end

    subgraph Online["Online Query Pipeline (FastAPI)"]
        Q["Developer Query +\nMetadata Filters\n(repo, file, lang, branch)"] --> E1["Dense Search\npgvector (Top 30)"]
        Q --> E2["Lexical Search\nbm25s (Top 30)"]
        E1 --> F["5. Reciprocal Rank\nFusion (RRF -> Top 20)"]
        E2 --> F
        F --> G["6. Cross-Encoder\nReranker (-> Top K)"]
        G --> H["7. Graph Context Expansion\n+ Deduplication +\nToken Budget"]
        H --> I["Provider-Independent LLM\n(Gemini Default | OpenAI | Ollama)\n-> Grounded SSE + Citations [1]"]
    end
```

---

## 2. Stage 1: Repository Filtering & Secret Redaction

Before parsing any file, Celery applies two protective passes:

1. **Noise & Size Filtering:**
   - Skip vendored/generated directories: `.git/`, `node_modules/`, `.venv/`, `venv/`, `__pycache__/`, `dist/`, `build/`, `.next/`, `coverage/`, `.idea/`, `.vscode/`.
   - Skip binaries, images, media, lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `poetry.lock`), and minified files (`*.min.js`).
   - Enforce `MAX_SINGLE_FILE_BYTES = 1 MB` and `MAX_FILES_PER_REPO = 5,000`.
2. **Secret & Credential Detection (Mandatory Pre-Indexing Guard):**
   - Scan every file (and skip `.env`, `*.pem`, `*.key`, `id_rsa`) using regex patterns (API keys for Google/Gemini, OpenAI, AWS, GitHub PATs, JWTs, private key headers, DB connection strings) and high-entropy token checks.
   - Detected secrets are replaced with `[REDACTED_SECRET]` *before* chunking, embedding, `bm25s` indexing, or storing snippets—guaranteeing repository secrets are **never exposed to the LLM**.

---

## 3. Stage 2: Tree-sitter AST Parsing

### Supported Languages
- **Initial Release (Tree-sitter AST Parsing):**
  - **Python** (`.py`)
  - **JavaScript** (`.js`, `.jsx`, `.mjs`, `.cjs`)
  - **TypeScript** (`.ts`, `.tsx`)
- **Non-Code Text Fallback:** Markdown (`.md`), JSON, YAML, TOML, SQL, HTML, CSS, Dockerfile, Shell (`.sh`) use heading/block-aware line chunking so docs and configs remain searchable.
- **Future Versions (Explicitly Deferred):** **Java, Go, and Rust** Tree-sitter grammars will be added after the initial release.

### What Tree-sitter Extracts
1. **Symbols & Boundaries:** Functions, methods, classes, interfaces, type aliases, arrow functions—with exact 1-indexed `start_line` and `end_line`.
2. **Hierarchy:** Enclosing `parent_symbol` (e.g., class name for a method) and module-level headers/imports.
3. **Static Relationships (for NetworkX):** Import statements, class inheritance/implements, function/class definitions, and call expressions.

---

## 4. Stage 3: AST-Aware Code Chunking & Metadata Enrichment

### Chunking Rules
- Keep top-level functions, methods, and small classes (`<= 450` tokens) intact as single semantic chunks.
- Decompose large classes into a `class_header` chunk (signature, docstring, fields) plus individual `method` chunks carrying `parent_symbol`.
- If a single function exceeds `600` tokens, split on logical child blocks with `50`-token overlap while prepending the function signature to each sub-chunk.
- Store filterable metadata on every chunk: `repository_id`, `file_path`, `branch`, `language`, `chunk_type`, `symbol_name`, `parent_symbol`, `start_line`, `end_line`, `content_hash`, and `token_count`.

### Context Enrichment (`embedding_text` vs `content`)
- **`content`**: The clean, secret-redacted source snippet displayed to users and cited by line number.
- **`embedding_text`**: Prepends structured metadata so embeddings and `bm25s` understand where the snippet lives:
  ```text
  File: backend/app/services/auth_service.py
  Branch: main
  Language: python
  Symbol: AuthService.rotate_refresh_token (method)
  Lines: 84-122
  ---
  def rotate_refresh_token(self, raw_token: str) -> TokenPair:
      ...
  ```

---

## 5. Stage 4: Dual Indexing (`pgvector` + `bm25s`)

### 5.1 Dense Embeddings (`BAAI/bge-small-en-v1.5`)
- **Initial Model:** `BAAI/bge-small-en-v1.5` via **Sentence Transformers**.
- **Dimension:** `384` (stored in PostgreSQL `pgvector` `VECTOR(384)` with HNSW cosine index `vector_cosine_ops`).
- **Batching & Caching:** Chunks are embedded in CPU-friendly batches (e.g., `batch_size=32`, L2-normalized). Downloaded Hugging Face weights are cached on the persistent `hf_cache` Docker volume.
- **Query Prefix:** Queries use the BGE retrieval prefix (`"Represent this sentence for searching relevant passages: "`), while indexed chunks do not.
- **Model Configurability & Reindex Enforcement:** `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION`, and `EMBEDDING_DIM` are configurable via environment variables and recorded on `repositories` and `indexing_jobs`. Changing the embedding model marks existing repositories as `reindex_required` and blocks mismatched vector searches until reindexed.

### 5.2 Primary Lexical Search (`bm25s`) & Atomic Index Versioning
- **Single Lexical System:** RepoMind uses **`bm25s`** as its sole primary lexical search engine. We intentionally do **not** duplicate lexical search in PostgreSQL `tsvector` so there is one clean source of truth, zero duplicate storage/indexing overhead, and full control over code-aware tokenization.
- **Code-Aware Tokenizer:** Preserves lowercased full identifiers (`rotate_refresh_token`, `verifyAccessToken`) *and* emits split sub-tokens (`rotate`, `refresh`, `token`, `verify`, `access`, `token`) along `camelCase`, `PascalCase`, `snake_case`, `/`, and `.` boundaries.
- **Index Versioning & Manifest:** Every `bm25s` index is permanently associated with:
  1. `commit_sha` (or ZIP content SHA-256),
  2. `index_version` (unique version identifier), and
  3. `tokenizer_config` (exact tokenizer version & splitting flags) stored both in `/data/repos/{repo_id}/bm25s/{index_version}/manifest.json` and in PostgreSQL (`repositories.bm25_index_version`, `bm25_commit_sha`, `bm25_tokenizer_config`).
- **Atomic Publish (Never Overwrite a Working Index):**
  1. Build the new `bm25s` index and chunk metadata table inside a temporary staging directory (`/data/repos/{repo_id}/bm25s/.staging-{index_version}/`).
  2. Validate integrity (verify `manifest.json`, index load check, and chunk count match).
  3. Atomically rename/publish to `/data/repos/{repo_id}/bm25s/{index_version}/` and update `repositories.bm25_index_version` + `bm25_index_path` in the database commit.
  4. If anything fails before publish, delete only the staging directory—leaving the previously working index untouched. Old retired version directories are cleaned up asynchronously after active readers finish.
- **API Caching & Filtering:** FastAPI caches loaded `bm25s` indexes in a bounded LRU cache keyed by `(repo_id, bm25_index_version)` and applies metadata filters (`file`, `language`, `branch`) before returning top-`30` lexical candidates.

---

## 6. Stage 5: Hybrid Retrieval (RRF), Reranking & Graph-Based Context Expansion

### 6.1 Metadata Filtering
Before or during candidate selection, both `pgvector` and `bm25s` respect active filters:
- `repository_id` (always required)
- `branch` (optional, defaults to repository's indexed branch)
- `language` (optional list, e.g., `["python", "typescript"]`)
- `file` / `path_prefix` (optional exact file list or directory prefix)

### 6.2 Reciprocal Rank Fusion (RRF)
Combines top-`30` `pgvector` results and top-`30` `bm25s` results without needing brittle score scaling:

$$\text{RRF}(d) = \frac{1}{k + \text{rank}_{\text{dense}}(d)} + \frac{1}{k + \text{rank}_{\text{bm25s}}(d)} \quad (k = 60)$$

Outputs the top `20` fused candidates.

### 6.3 Cross-Encoder Reranking
- Model: `cross-encoder/ms-marco-MiniLM-L-6-v2` (~90 MB, CPU-friendly).
- Scores each `(query, embedding_text)` pair jointly so query terms attend directly to code tokens, selecting the highest-precision top `K` (`default: 5–6`) primary chunks.

### 6.4 Graph-Based Context Expansion, Deduplication & Token Budgeting
Why expand via the dependency graph? Suppose the top reranked chunk is `login()` in `auth_router.py`, which calls `AuthService.verify_password()` in `auth_service.py`. Without seeing `verify_password()`, the LLM only gets half the picture!

- **Expansion Rule:** For the top `3` reranked chunks, look up their 1-hop `static_verified` (and high-confidence `inferred`) neighbors in the repository's NetworkX graph (e.g., directly imported symbol definitions, parent class headers, or called local functions).
- **Marking Provenance:** Expanded chunks are tagged `source_stage = "graph_expansion"` (distinguished from `"retrieval"`).
- **Context Deduplication:** Deduplicate by `chunk_id`, `content_hash`, and overlapping `(file_path, start_line..end_line)` ranges so the same code is never sent twice.
- **Context-Window Management:** Enforce a strict token budget (e.g., max `4,500` tokens for code context: reserve at least `70%` for primary reranked chunks and up to `30%` for graph-expanded chunks, plus max `1,200` tokens for recent conversation history).

---

## 7. Provider-Independent LLM Architecture

RepoMind isolates all LLM interactions behind a clean adapter contract (`app/rag/llm/base.py`) so the RAG pipeline never depends on vendor-specific SDK payloads.

### Common Adapter Interface (`BaseLLMAdapter`)
Every adapter implements:
- `stream_chat(messages, model, temperature, max_tokens, cancel_check) -> AsyncIterator[LLMStreamChunk]`
- `generate_structured(messages, response_schema: type[BaseModel], model) -> BaseModel` (for LLM-as-a-Judge evaluation and structured impact briefs)
- `estimate_cost(prompt_tokens, completion_tokens, model) -> Decimal`

### Supported Providers & Fallback
| Provider | Role | Config Environment Variables |
| :--- | :--- | :--- |
| **Google Gemini** | **Primary / Default** | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite` |
| **OpenAI** | Supported Switch / Fallback | `OPENAI_API_KEY`, `OPENAI_MODEL=gpt-4o-mini` |
| **Local Ollama** | Supported Local / Zero-Cost Switch / Fallback | `OLLAMA_BASE_URL=http://host.docker.internal:11434`, `OLLAMA_MODEL=qwen2.5-coder:7b` |

- **Fallback Orchestration (`LLMRouter`) — Pre-First-Token Rule:**
  - If `LLM_FALLBACK_PROVIDER` is configured (e.g., `openai` or `ollama`) and the primary provider fails **before the first response token is emitted** (e.g., connection timeout, `429` rate limit, `5xx` upstream error), `LLMRouter` logs the failure (without leaking secrets), seamlessly switches to the fallback provider, and records `fallback_used = true` on `chat_runs`.
  - **Once the first response token has been emitted** (`first_token_emitted = true`), provider fallback is **strictly disabled**. If the active stream fails mid-response, the worker halts, persists the partial state and error metadata in `chat_runs`, and emits a structured SSE `error` event so the user never receives silently spliced or duplicated output from two different models.
- **Grounded Prompting, Context Assembly & Citation Validation (`app/rag/context_builder.py`, `app/rag/citations.py`):** Retrieved Stage 4 chunks are deduplicated, scrubbed for secrets, fitted to `CHAT_CONTEXT_TOKEN_BUDGET`, assigned sequential evidence identifiers (`[E1]`, `[E2]`, ...), and fenced inside `<code_context>...</code_context>` tags treated strictly as untrusted data. After streaming completes, the backend validates every `[E<n>]` marker against the exact retrieved evidence map, strips any invented citation IDs, and links each valid citation to its ground-truth repository file, commit SHA, and 1-based inclusive line range.

---

## 8. Dependency Graph & Change-Impact Engine (NetworkX)

During indexing, Tree-sitter extracts:
- **Nodes:** Files, classes, functions/methods, and optional external package nodes.
- **Edges:** File dependencies (`imports`), class relationships (`inherits`, `implements`), definitions (`defines`), and available call relationships (`calls`).

### Epistemic Honesty: Static vs. Inferred vs. Unresolved
Static analysis of dynamic languages (Python, JavaScript, TypeScript) has real limits (e.g., reflection, `getattr`, dynamic imports, dependency injection, runtime duck typing). Therefore:
1. Every edge stores `resolution_status`:
   - **`static_verified`** (`confidence = 1.0`): Explicitly resolved module import, class inheritance, or local symbol definition confirmed in the AST and file index.
   - **`inferred`** (`confidence = 0.4–0.85`): Plausible match inferred by symbol name/import alias or heuristic method resolution (e.g., `service.login()` matched to a single `login` method in an imported class).
   - **`unresolved`** (`confidence = 0.0`): Dynamic or ambiguous target that could not be statically resolved (recorded transparently instead of guessing silently).
2. **Non-Negotiable Disclaimer:** Both the UI and LLM impact prompts explicitly state that **static analysis identifies structural dependencies and never proves runtime execution behavior**.

### Graph & Change-Impact Capabilities
- **Metrics (NetworkX):** `in_degree`, `out_degree`, `nx.pagerank(G)`, and bounded circular dependency detection (`nx.simple_cycles`).
- **Change-Impact Analysis:** Reverse BFS on `G.reverse()` up to depth `1–4`, tagging each impacted path as `static_verified` or `inferred`, scoring blast-radius risk (`0–100`), identifying likely affected test files, and optionally generating a grounded impact summary.

---

## 9. RAG Evaluation Framework

RepoMind's Evaluation Dashboard proves—with real measurements—how each retrieval stage affects quality, speed, and cost.

### 5 Comparable Retrieval Modes
1. `vector` — Dense `pgvector` only
2. `bm25` — Lexical `bm25s` only
3. `hybrid` — `pgvector` + `bm25s` via RRF
4. `hybrid_rerank` — Hybrid + Cross-Encoder reranking
5. `graph_enhanced` — Hybrid + Cross-Encoder + 1-hop NetworkX context expansion

### 10 Required Evaluation Metrics

| Metric | Type | Definition |
| :--- | :--- | :--- |
| **`Recall@5`** | Deterministic Retrieval | Fraction of `expected_files` present in top 5 retrieved results. |
| **`Precision@5`** | Deterministic Retrieval | Fraction of top 5 retrieved results that match `expected_files`. |
| **`MRR`** | Deterministic Retrieval | Mean Reciprocal Rank (`1 / rank` of first relevant result). |
| **`nDCG@5`** | Deterministic Retrieval | Normalized Discounted Cumulative Gain @ 5—rewards placing relevant files at rank 1–2 over rank 4–5. |
| **`Context Precision`** | Retrieval Ranking Quality | Average precision across rank positions of relevant chunks in the final prompt context. |
| **`Faithfulness`** | LLM-as-a-Judge / Manual | `0.0–1.0` score measuring whether every claim in the answer is grounded in retrieved context (using structured JSON judge output). |
| **`Citation Accuracy`** | Deterministic Grounding | Fraction of `[n]` inline citations referencing valid retrieved context indices and matching real files/symbols. |
| **`Retrieval Latency`** | Operational (ms) | Mean & p95 time spent in embedding + retrieval + reranking + graph expansion. |
| **`Token Consumption`** | Operational (tokens) | Prompt + completion tokens per query and per run. |
| **`Cost per Query`** | Operational (USD) | Calculated from actual token usage and configurable provider model rates (`$0.00` for local Ollama). |

### Provenance & Anti-Fabrication Rule
- RepoMind **never fabricates benchmark results**.
- Every run and case result carries an explicit `result_origin` badge in the database, API, and UI:
  - `measured` — Computed live by the Celery evaluation runner on an actual indexed repository.
  - `sample` — Clearly labeled example dataset/fixture (never mixed into measured charts by default).
  - `manually_reviewed` — Audited or overridden by a human developer with reviewer timestamp and notes.
