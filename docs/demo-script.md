# RepoMind — 3–5 Minute Technical Demo Script

**Target Duration:** 4 minutes (3:30–4:45)  
**Prerequisites:** Stack running locally via `docker compose up --build` (Frontend at `http://localhost:3000`, FastAPI at `http://localhost:8000`, PostgreSQL 16 + `pgvector`, Redis 7, Celery worker). Optional: `GEMINI_API_KEY` set in `.env` for live Gemini chat streaming.

---

## 0:00 – 0:30 | Opening & Problem Statement

- **Screen:** `http://localhost:3000/` (Landing Page)
- **Navigation:** Scroll briefly to the Live Connectivity panel and 6-step RAG Pipeline Explorer, then click **Sign In / Dashboard**.
- **Narration:**  
  *"Developers spend most of their time understanding unfamiliar codebases. Standard code-chat tools slice files arbitrarily, miss exact symbol names in vector search, hallucinate citations, and can't tell you what breaks when you change a function. RepoMind solves this by combining Tree-sitter AST parsing, hybrid pgvector + BM25S retrieval, honest NetworkX dependency graphs, and Change-Impact Analysis."*
- **Expected Visible Result:** Midnight-navy glassmorphism landing page showing green connectivity badges (`FastAPI`, `PostgreSQL 16`, `pgvector`, `Redis 7 & Celery Worker`).

---

## 0:30 – 1:15 | Repository Connection & Ingestion Pipeline

- **Screen:** `http://localhost:3000/dashboard`
- **Navigation:**
  1. Show the active workspace badge in the header (`Workspace Switcher` with RBAC role).
  2. Click **Connect GitHub Repo**, enter `https://github.com/pallets/itsdangerous`, branch `main`, and click **Connect & Ingest** (or open an already-indexed repository card to keep demo pacing tight).
  3. Click into the repository card (`/repos/[repoId]`).
- **Narration:**  
  *"Every repository is workspace-isolated and treated strictly as untrusted static text — RepoMind never executes repo code. Our Celery worker validates the GitHub URL against SSRF, shallow-clones with hooks disabled, scans and redacts secrets before indexing, parses Python/JS/TS with Tree-sitter, embeds 384-dim BGE vectors into PostgreSQL pgvector, and atomically publishes a versioned bm25s lexical index."*
- **Expected Visible Result:** Live SSE job progress badge transitioning to `READY`, displaying file, symbol, and chunk counts alongside zero exposed secrets.

---

## 1:15 – 2:00 | Hybrid Search Playground & Strategy Comparison

- **Screen:** `http://localhost:3000/repos/[repoId]/search`
- **Navigation:**
  1. Enter `base64_encode` (or `How does Signer verify a signature?`).
  2. Run once with **BM25S Only** (~1 ms), then switch to **Hybrid + Reranker** and click **Run Search**.
- **Narration:**  
  *"Different questions favor different retrieval strategies. Exact symbol lookups like `base64_encode` return in ~1 millisecond with our code-aware BM25S tokenizer. Conceptual questions benefit from dense BGE embeddings fused via Reciprocal Rank Fusion and optional Cross-Encoder reranking — which is configurable because reranking adds ~530–600 ms on CPU."*
- **Expected Visible Result:** Ranked code chunks with exact file paths, 1-based line ranges, retrieval source badges (`vector`, `bm25`), RRF/rerank scores, and millisecond latency breakdown.

---

## 2:00 – 2:45 | Grounded AI Chat with Verifiable Citations

- **Screen:** `http://localhost:3000/chat?repoId=[repoId]`
- **Navigation:**
  1. Open **Retrieval** settings and toggle **Use Architecture Graph** ON.
  2. Ask: `"How does TimestampSigner validate token expiration?"` and press `Enter`.
  3. Watch SSE tokens stream in; click the `[E1]` citation badge, then click **Full File**.
- **Narration:**  
  *"Chat runs execute durably in a dedicated Celery worker streaming over Redis Streams with `Last-Event-ID` reconnection and cooperative cancellation. Every code snippet is fenced in `<code_context>` tags against prompt injection, and backend citation validation strips any invalid `[Exx]` reference before persistence. Clicking `[E1]` opens the exact snippet and jumps straight to the highlighted lines in the File Explorer."*
- **Expected Visible Result:** Streaming grounded answer with `[E1]` badge → Citation Viewer showing exact line range → Explorer opening `src/itsdangerous/timed.py` with highlighted lines.

---

## 2:45 – 3:25 | Interactive Architecture Graph Explorer

- **Screen:** `http://localhost:3000/repos/[repoId]/architecture`
- **Navigation:**
  1. Click a key node (e.g., `base64_encode` or `Signer`) on the React Flow canvas.
  2. Click **Expand Neighborhood** in the Entity Inspector.
  3. Click an edge to display its `resolution_method` and `confidence`.
- **Narration:**  
  *"RepoMind persists a versioned NetworkX `MultiDiGraph` in PostgreSQL. Crucially, we stay honest about static analysis: every edge shows whether it was statically resolved (`static_imported_symbol`, `static_import_resolved`) or inferred (`inferred_unique_symbol`), with calibrated confidence."*
- **Expected Visible Result:** Interactive React Flow graph with tier layout, neighborhood focus, and inspector panel showing edge provenance and confidence.

---

## 3:25 – 4:10 | Stage 7 Change-Impact Analysis

- **Screen:** `http://localhost:3000/repos/[repoId]/impact`
- **Navigation:**
  1. Select **Manual Files & Symbols** (or **Git Revisions**), pick `src/itsdangerous/encoding.py` → `base64_encode`, and click **Run Change-Impact Analysis**.
  2. Inspect the **Dependency Propagation Graph**, **Impacted Components** table, and **Regression Test Recommendations**.
- **Narration:**  
  *"Before merging a change, developers can trace its reverse-dependency blast radius. Modifying `base64_encode` surfaces direct callers across `signer.py`, `timed.py`, and `url_safe.py`, scores each component deterministically, and recommends `test_encoding.py` for regression testing — without ever executing repository code."*
- **Expected Visible Result:** Left-to-right propagation canvas (`Changed Seed → Direct → Transitive`), deterministic 0–100 impact scores, evidence paths, and clickable regression test recommendations.

---

## 4:10 – 4:35 | Closing Summary & Engineering Highlights

- **Screen:** Return to `/dashboard` or GitHub Actions CI run (`ci.yml`).
- **Narration:**  
  *"To validate RepoMind beyond toy fixtures, we benchmarked it on three real open-source repos (`itsdangerous`, `ky`, and `flask`), fixed three real-world chunking and TypeScript/Python import bugs — cutting `ky` chunk bloat by 71% and increasing resolved TS imports 22× — and verified the entire stack against live PostgreSQL 16, `pgvector`, Redis 7, and Celery workers in GitHub Actions CI."*
