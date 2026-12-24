# Stage 7 — Advanced Change-Impact Analysis Architecture

## 1. Overview

RepoMind's **Change-Impact Analysis** system helps developers understand the downstream consequences of modifying code **before** committing or merging changes. It reuses the existing Stage 3 Tree-sitter symbols/files, Stage 6 versioned NetworkX + PostgreSQL architecture graphs, Redis + Celery asynchronous worker infrastructure, and optional Stage 5 grounded LLM adapter layer.

> [!IMPORTANT]
> **Static Analysis Honesty:** Change-impact findings are derived from static AST and dependency graph analysis. Static analysis **cannot** prove dynamic runtime execution, reflection, monkey-patching, or guarantee that a change will or will not cause a bug. Impact scores measure static dependency strength (`0–100`), **not** failure probability.

---

## 2. System Architecture

```mermaid
flowchart LR
    UI["Next.js Impact Dashboard<br/>(/repos/[repoId]/impact)"] -->|"POST /impact-analyses (202)<br/>GET /events (SSE)"| API["FastAPI v1<br/>app/api/v1/impact.py"]
    API -->|"Enqueue task (indexing queue)"| REDIS["Redis 7 Broker & Streams"]
    REDIS --> WORKER["Celery Worker<br/>run_change_impact_analysis_task"]
    WORKER --> CD["Change Detector & Normalizer<br/>(Git Diff / Manual / Unified Diff)"]
    CD --> SR["Deterministic Symbol Resolver<br/>(Target & Base Graph Versions)"]
    SR --> TR["Bounded Reverse-Dependency BFS<br/>(CALLS, IMPORTS, INHERITS, REFERENCES, EXPORTS)"]
    TR --> SC["Deterministic Scorer & Classifier<br/>(CRITICAL / HIGH / MEDIUM / LOW / UNRESOLVED)"]
    TR --> TD["Graph-Backed Test Discovery"]
    TR --> AD["Static API & Export Discovery"]
    SC --> EX["Deterministic Explanations<br/>(+ Optional Stage 5 LLM Summary)"]
    EX --> PG["PostgreSQL 16<br/>(change_impact_* tables)"]
    WORKER -->|"Progress events"| REDIS
    REDIS -->|"SSE stream"| UI
```

---

## 3. Change Detection & Normalization

All three supported change input methods normalize into a deterministic `ChangeSet` (`ChangeSetItem` list):

1. **Git Revision Comparison (`git_diff`):** Validates safe Git revision specifiers (rejecting flag-like values starting with `-`) and runs read-only local `git diff --name-status -M` and `git diff -U0` against the cloned repository checkout. Detects added, modified, deleted, and renamed files plus changed line ranges mapped to Stage 3 AST symbols.
2. **Manual Selection (`manual_selection`):** Designed for ZIP-uploaded repositories or targeted pre-commit checks. Developers select one or more files, specific AST symbols, optional line ranges, and change types. Clearly labeled as a manually supplied change set.
3. **Unified Diff Upload (`unified_diff`):** Parses `---`/`+++` headers and `@@ -a,b +c,d @@` hunks statically with strict size (`512 KB`), file count (`100`), and path-traversal (`..`, absolute paths, NUL bytes) validation. Patches are **never applied** and code is **never executed**.

---

## 4. Deterministic Symbol Resolution & Graph Versioning

- Matches each `ChangeSetItem` strictly within its repository and file path using exact `symbol_id`, `qualified_name`, unique-in-file `symbol_name`, or overlapping line ranges.
- Never guesses by bare symbol name across unrelated modules.
- Resolves deleted symbols against `base_graph_version` when available; records unresolved or ambiguous changes explicitly as `UNRESOLVED`.
- Records `base_graph_version_id` and `target_graph_version_id` and warns if the active graph is stale or revision-mismatched.

---

## 5. Dependency Direction & Bounded Reverse Traversal

In RepoMind's Stage 6 `MultiDiGraph`, all dependency edges are oriented:

```text
dependent (source_node_id) ──[CALLS | IMPORTS | INHERITS | REFERENCES | EXPORTS]──▶ dependency (target_node_id)
```

Therefore, when a helper function such as `verify_token()` changes, **impact propagation follows incoming edges (`target_node_id → source_node_id`)**:
- `AuthService.login() ──[CALLS]──▶ verify_token()` ⇒ `AuthService.login()` is directly impacted (`depth = 1`).
- `verify_token() ──[CALLS]──▶ leaf_format()` ⇒ `leaf_format()` is **not** impacted.
- `CONTAINS` and `DEFINES` represent structural ownership and are used only to map file-level seeds to contained symbols and aggregate affected files/modules.
- Traversal is cycle-safe, deduplicates affected nodes by stable `node_id`, preserves the shortest path plus up to 2 bounded alternate independent paths, and enforces hard bounds (`max_depth ≤ 5`, `max_nodes ≤ 300`, `max_edges ≤ 1000`).

---

## 6. Transparent Impact Scoring & Classification

Every impacted node receives a deterministic static impact score in `[0.0, 100.0]`:

- `base_weight`: `CALLS` (38), `INHERITS` (36), `EXPORTS` (34), `IMPORTS` (30), `REFERENCES` (26)
- `depth_factor = 1 / (1 + 0.55 * (depth - 1))`
- `confidence_factor = 0.5 + 0.5 * path_confidence`
- `static_bonus`: `+12` when all hops are statically verified, else `+4`
- `multi_path_bonus`: `+min(15, 5 * (path_count - 1))`
- `public_bonus`: `+10` for public/exported interfaces
- `direct_bonus`: `+15` when `depth == 1`

**Classification:**
- `CRITICAL`: direct dependent (`depth == 1`) with `score ≥ 78` or public interface reached via ≥ 2 independent paths.
- `HIGH`: direct dependent or `score ≥ 60`.
- `MEDIUM`: indirect dependent (`depth ≥ 2`) with `35 ≤ score < 60`.
- `LOW`: indirect dependent with `score < 35`.
- `UNRESOLVED`: unresolved change items or low-confidence non-static edges (`confidence < 0.35`).

---

## 7. Test Discovery & API Endpoint Discovery

- **Test Discovery (`test_discovery.py`):** Identifies Python (`test_*.py`, `*_test.py`, `unittest`/`pytest`) and JS/TS (`*.test.ts/tsx/js/jsx`, `*.spec.ts/tsx/js/jsx`) test files/symbols **strictly via actual graph dependency edges** to changed seeds or impacted components (`DIRECT_TEST_CANDIDATE`, `DEPENDENCY_TEST_CANDIDATE`, `RELATED_TEST_CANDIDATE`). Never recommends tests by filename word similarity. Returns `"No directly associated test was identified."` when none match. Never executes repository tests.
- **API & Public Interface Discovery (`api_discovery.py`):** Statically scans sanitized source files for FastAPI decorators (`@router.get/post/...`), Express route registrations (`router.get/post/...`), and exported TypeScript/JavaScript symbols (`export function/class/interface/type/const`). Never fabricates HTTP methods or route paths.

---

## 8. Database Schema & REST/SSE APIs

- **Migration:** `backend/alembic/versions/0012_stage7_change_impact_analysis.py` creates `change_impact_analyses`, `change_impact_items`, `change_impact_test_recommendations`, and `change_impact_api_endpoints` (all workspace/repository isolated and cleaned up on repository deletion).
- **Endpoints (`backend/app/api/v1/impact.py`):**
  - `POST /api/v1/repos/{repo_id}/impact-analyses` (`202 Accepted`, `MEMBER+`, CSRF)
  - `GET /api/v1/repos/{repo_id}/impact-analyses` (`VIEWER+`, paginated + status/revision filter)
  - `GET /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}` (`VIEWER+`, full detail + React Flow subgraph)
  - `GET /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/items` (`VIEWER+`, filtered + paginated)
  - `GET /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/tests` (`VIEWER+`)
  - `GET /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/apis` (`VIEWER+`)
  - `POST /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/cancel` (`MEMBER+`, CSRF)
  - `DELETE /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}` (`ADMIN/OWNER`, CSRF)
  - `GET /api/v1/repos/{repo_id}/impact-analyses/{analysis_id}/events` (`VIEWER+`, SSE stream)

---

## 9. Optional AI Explanation Layer & Security

- Optional AI summaries reuse the Stage 5 LLM router (`Gemini` / `OpenAI` / `Ollama`), fencing redacted structured findings inside `<impact_evidence>` tags. The LLM **cannot** modify deterministic items, scores, classifications, tests, or endpoints. If unavailable, the report succeeds with the deterministic summary.
- All endpoints require HttpOnly session cookies, CSRF tokens on mutations, workspace membership verification, RBAC, path-traversal protection, revision validation, and bounded graph traversal.

---

## 10. Known Limitations & Running Tests

- Dynamic runtime dispatch, dependency injection containers, reflection, and dynamically mounted routes cannot be statically proven.
- Git revision comparisons require a Git-backed repository checkout; ZIP uploads use manual selection or unified diff input.
- **Run Stage 7 backend tests:** `cd backend && ./.venv/bin/pytest tests/test_stage7_change_impact_analysis.py -v`
- **Run full regression suite:** `cd backend && ./.venv/bin/ruff check . && ./.venv/bin/pytest -v`
- **Run frontend verification:** `cd frontend && npm run typecheck && npm run lint && npm test && npm run build && npm run test:e2e`
