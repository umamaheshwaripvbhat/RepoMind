"""Phase 2 Real-World Validation Regression Tests & Live Public GitHub CI E2E Test.

Covers:
1. Unit regressions for real-world defects discovered during Phase 2 validation:
   - P2-001: Module-level blank-line chunk coalescing in `app.rag.chunker`
   - P2-002: TypeScript ESM `.js` -> `.ts`/`.tsx` import resolution in `graph_resolver`
   - P2-003: Production package priority (`src/` / `__init__.py` over `tests/` fixtures)
2. Live PostgreSQL 16 + pgvector + Redis 7 + Celery worker end-to-end validation
   against a real public GitHub repository (`https://github.com/pallets/itsdangerous`)
   when `REQUIRE_LIVE_INFRA=1` in GitHub Actions CI.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.models.graph import GraphNodeType, GraphRelationshipType, GraphResolutionMethod
from app.models.parsing import FileImport
from app.rag.chunker import generate_code_chunks
from app.rag.parser import parse_source_file
from app.services.graph.graph_resolver import StaticRelationshipResolver
from app.services.graph.graph_types import BuiltNode


def test_p2_001_chunker_coalesces_module_level_blocks_across_blank_lines() -> None:
    """P2-001: Blank lines between module-level statements must not fragment into tiny chunks."""
    ts_lines = ["import test from 'ava';", "import ky from '../source/index.js';", ""]
    for i in range(40):
        ts_lines.extend(
            [
                f"test('case {i}', async t => {{",
                f"  const value = {i} + 1;",
                "  t.true(value > 0);",
                "});",
                "",
            ]
        )
    source = "\n".join(ts_lines)
    parsed = parse_source_file(
        file_path="test/hooks.ts", language="typescript", source_text=source
    )
    chunks = generate_code_chunks(parsed=parsed, source_text=source, branch="main")
    module_chunks = [c for c in chunks if c.chunk_type == "module_header"]
    # Previously emitted ~40 tiny 4-line chunks; coalescing keeps it compact (<= 5 chunks).
    assert 1 <= len(module_chunks) <= 5


def test_p2_002_graph_resolver_resolves_typescript_esm_js_extension_imports() -> None:
    """P2-002: TypeScript ESM imports ending in `.js` must resolve to `.ts` source files."""
    ky_node = BuiltNode(
        node_id="file:source/core/Ky.ts",
        node_type=GraphNodeType.FILE,
        name="Ky.ts",
        qualified_name="source/core/Ky.ts",
        file_path="source/core/Ky.ts",
        language="typescript",
        start_line=1,
        end_line=100,
    )
    norm_node = BuiltNode(
        node_id="file:source/utils/normalize.ts",
        node_type=GraphNodeType.FILE,
        name="normalize.ts",
        qualified_name="source/utils/normalize.ts",
        file_path="source/utils/normalize.ts",
        language="typescript",
        start_line=1,
        end_line=30,
    )
    resolver = StaticRelationshipResolver(
        nodes={ky_node.node_id: ky_node, norm_node.node_id: norm_node},
        file_nodes_by_path={
            "source/core/Ky.ts": ky_node,
            "source/utils/normalize.ts": norm_node,
        },
        module_nodes_by_name={},
        symbol_nodes_by_db_id={},
        symbols_by_file={},
    )
    resolved = resolver.resolve_import_target_file(
        importing_file_path="source/core/Ky.ts",
        source_module="../utils/normalize.js",
        is_relative=True,
    )
    assert resolved is not None
    assert resolved.file_path == "source/utils/normalize.ts"

    # Also verify full resolve_imports creates a static_import_resolved IMPORTS edge
    imp = FileImport(
        repository_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        file_id=uuid.uuid4(),
        index_version="idx-v1",
        source_module="../utils/normalize.js",
        imported_names=["normalizeRequestMethod"],
        alias=None,
        import_kind="es_import",
        is_relative=True,
        line_number=33,
        raw_statement="import {normalizeRequestMethod} from '../utils/normalize.js';",
    )
    resolver.resolve_imports({"source/core/Ky.ts": [imp]})
    import_edges = [
        e for e in resolver.edges.values() if e.relation_type == GraphRelationshipType.IMPORTS
    ]
    assert len(import_edges) == 1
    assert import_edges[0].target_node_id == norm_node.node_id
    assert import_edges[0].resolution_method == GraphResolutionMethod.STATIC_IMPORT_RESOLVED


def test_p2_003_graph_resolver_prioritizes_src_package_over_test_fixture() -> None:
    """P2-003: Absolute Python package imports resolve to src/<pkg>/__init__.py first."""
    prod_init = BuiltNode(
        node_id="file:src/flask/__init__.py",
        node_type=GraphNodeType.FILE,
        name="__init__.py",
        qualified_name="src/flask/__init__.py",
        file_path="src/flask/__init__.py",
        language="python",
        start_line=1,
        end_line=40,
    )
    test_fixture = BuiltNode(
        node_id="file:tests/test_apps/cliapp/inner1/inner2/flask.py",
        node_type=GraphNodeType.FILE,
        name="flask.py",
        qualified_name="tests/test_apps/cliapp/inner1/inner2/flask.py",
        file_path="tests/test_apps/cliapp/inner1/inner2/flask.py",
        language="python",
        start_line=1,
        end_line=10,
    )
    caller = BuiltNode(
        node_id="file:examples/celery/src/task_app/__init__.py",
        node_type=GraphNodeType.FILE,
        name="__init__.py",
        qualified_name="examples/celery/src/task_app/__init__.py",
        file_path="examples/celery/src/task_app/__init__.py",
        language="python",
        start_line=1,
        end_line=20,
    )
    # Intentionally insert test fixture BEFORE production package to verify priority sorting
    resolver = StaticRelationshipResolver(
        nodes={
            test_fixture.node_id: test_fixture,
            prod_init.node_id: prod_init,
            caller.node_id: caller,
        },
        file_nodes_by_path={
            test_fixture.file_path: test_fixture,
            prod_init.file_path: prod_init,
            caller.file_path: caller,
        },
        module_nodes_by_name={},
        symbol_nodes_by_db_id={},
        symbols_by_file={},
    )
    resolved = resolver.resolve_import_target_file(
        importing_file_path=caller.file_path,
        source_module="flask",
        is_relative=False,
    )
    assert resolved is not None
    assert resolved.file_path == "src/flask/__init__.py"


def test_live_phase2_public_github_repo_end_to_end(tmp_path: Path) -> None:
    """Live CI validation: connect real public GitHub repo (pallets/itsdangerous) over
    real PostgreSQL 16 + pgvector + Redis 7 + Celery worker and verify Steps 1-21."""
    if os.getenv("REQUIRE_LIVE_INFRA", "0") != "1":
        pytest.skip(
            "Set REQUIRE_LIVE_INFRA=1 with live PostgreSQL 16, Redis 7, and network access."
        )

    from tests.test_stage65_live_postgres_redis_celery import (
        TEST_DATABASE_URL,
        TEST_REDIS_URL,
        _clear_test_rate_limits,
        _configured_worker_queues,
        _require_postgres,
        _require_redis,
        _spawn_live_celery_worker,
        _temporary_env,
        _wait_for_worker_ready,
    )

    _require_postgres()
    _require_redis()
    _clear_test_rate_limits()

    overrides = {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DATABASE_URL,
        "REDIS_URL": TEST_REDIS_URL,
        "CELERY_BROKER_URL": os.getenv("CELERY_BROKER_URL", TEST_REDIS_URL),
        "CELERY_RESULT_BACKEND": os.getenv("CELERY_RESULT_BACKEND", TEST_REDIS_URL),
        "REPO_WORKSPACE_DIR": str(tmp_path / "repos"),
        "BM25_INDEX_DIR": str(tmp_path / "bm25"),
        "REPOMIND_EMBEDDER_BACKEND": "deterministic_test",
    }
    env = {**os.environ, **overrides}
    queues = _configured_worker_queues()
    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)

    created_repo_ids: list[str] = []
    created_workspace_ids: list[str] = []
    created_user_ids: list[str] = []

    with _temporary_env(overrides):
        worker = _spawn_live_celery_worker(env, queues)
        try:
            _wait_for_worker_ready(worker, timeout_seconds=30.0)
            from fastapi.testclient import TestClient

            from app.main import app

            client = TestClient(app)

            # 1-3. Register, login session cookies, personal workspace
            email = f"phase2-gh-{uuid.uuid4().hex[:8]}@repomind.dev"
            csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            reg = client.post(
                "/api/v1/auth/register",
                headers={"X-CSRF-Token": csrf},
                json={
                    "full_name": "Phase 2 Live Validator",
                    "email": email,
                    "password": "StrongPassword!123",
                    "confirm_password": "StrongPassword!123",
                    "terms_accepted": True,
                },
            )
            assert reg.status_code == 201, reg.text
            csrf = reg.json()["csrf_token"]
            ws_id = reg.json()["workspaces"][0]["id"]
            created_workspace_ids.append(ws_id)
            created_user_ids.append(reg.json()["user"]["id"])

            # 4-5. Connect real public GitHub repository (pallets/itsdangerous)
            conn = client.post(
                "/api/v1/repos/github",
                headers={"X-CSRF-Token": csrf},
                json={
                    "workspace_id": ws_id,
                    "url": "https://github.com/pallets/itsdangerous",
                    "branch": "main",
                    "name": "pallets-itsdangerous-live",
                },
            )
            assert conn.status_code in (201, 202), conn.text
            repo_id = conn.json()["repository"]["id"]
            created_repo_ids.append(repo_id)

            # Wait for real Celery ingestion + secret scan
            detail: dict = {}
            deadline = time.time() + 120.0
            while time.time() < deadline:
                detail = client.get(f"/api/v1/repos/{repo_id}").json()
                if detail.get("status") in ("ready_for_parsing", "ready", "failed"):
                    break
                time.sleep(0.5)
            assert detail.get("status") in ("ready_for_parsing", "ready"), detail

            # 6. Trigger real Celery AST parsing & chunking
            parse_r = client.post(
                f"/api/v1/repos/{repo_id}/parse",
                headers={"X-CSRF-Token": csrf},
            )
            assert parse_r.status_code in (200, 202), parse_r.text
            pstat: dict = {}
            deadline = time.time() + 120.0
            while time.time() < deadline:
                pstat = client.get(f"/api/v1/repos/{repo_id}/parsing-status").json()
                if pstat.get("symbol_count", 0) > 0 and pstat.get("chunk_count", 0) > 0:
                    break
                time.sleep(0.5)
            assert pstat.get("symbol_count", 0) >= 50, pstat
            assert pstat.get("chunk_count", 0) >= 50, pstat

            # 7. Trigger real Celery pgvector + BM25S indexing
            idx_r = client.post(
                f"/api/v1/repos/{repo_id}/index",
                headers={"X-CSRF-Token": csrf},
                json={"force_rebuild": True},
            )
            assert idx_r.status_code in (200, 202), idx_r.text
            istat: dict = {}
            deadline = time.time() + 120.0
            while time.time() < deadline:
                istat = client.get(f"/api/v1/repos/{repo_id}/indexing-status").json()
                if (
                    istat.get("embedded_chunk_count", 0) >= pstat["chunk_count"]
                    and istat.get("vector_index_version")
                    and istat.get("bm25_index_version")
                ):
                    break
                time.sleep(0.5)
            assert istat.get("embedded_chunk_count", 0) >= 50, istat

            # 8-9. Browse File Explorer & open real source file
            files_r = client.get(f"/api/v1/repos/{repo_id}/files")
            assert files_r.status_code == 200
            files = files_r.json()
            enc_file = next(
                (f for f in files if f["file_path"] == "src/itsdangerous/encoding.py"),
                None,
            )
            assert enc_file is not None, "Expected src/itsdangerous/encoding.py in live clone"
            content_r = client.get(
                f"/api/v1/repos/{repo_id}/files/{enc_file['id']}/content"
            )
            assert content_r.status_code == 200
            assert "def base64_encode" in content_r.json()["content"]

            # 10-11. Compare retrieval modes on live PostgreSQL pgvector + bm25s
            for mode in ("vector", "bm25", "hybrid"):
                sr = client.post(
                    f"/api/v1/repos/{repo_id}/search",
                    headers={"X-CSRF-Token": csrf},
                    json={"query": "base64_encode", "mode": mode, "top_k": 5},
                )
                assert sr.status_code == 200, sr.text
                assert len(sr.json()["results"]) >= 1

            # 14-15. Build & verify Architecture Graph via live Celery worker
            gb_r = client.post(
                f"/api/v1/repos/{repo_id}/graph/rebuild",
                headers={"X-CSRF-Token": csrf},
                json={"force_rebuild": True},
            )
            assert gb_r.status_code in (200, 202), gb_r.text
            g_overview: dict = {}
            deadline = time.time() + 120.0
            while time.time() < deadline:
                ov = client.get(f"/api/v1/repos/{repo_id}/graph")
                if ov.status_code == 200 and ov.json().get("graph_available"):
                    g_overview = ov.json()
                    break
                time.sleep(0.5)
            else:
                pytest.fail("Timed out waiting for live GitHub graph build")
            assert g_overview["active_version"] is not None, g_overview
            assert g_overview["statistics"]["total_nodes"] >= 50
            assert g_overview["statistics"]["total_edges"] >= 100

            # 16-20. Run Stage 7 Change-Impact Analysis on base64_encode & verify persistence
            imp_r = client.post(
                f"/api/v1/repos/{repo_id}/impact-analyses",
                headers={"X-CSRF-Token": csrf},
                json={
                    "source_type": "manual_selection",
                    "manual_changes": [
                        {
                            "file_path": "src/itsdangerous/encoding.py",
                            "symbol_name": "base64_encode",
                            "change_type": "modified",
                        }
                    ],
                    "max_depth": 3,
                    "include_tests": True,
                    "include_api_endpoints": True,
                    "generate_ai_explanation": False,
                },
            )
            assert imp_r.status_code == 202, imp_r.text
            analysis_id = imp_r.json()["id"]
            deadline = time.time() + 120.0
            while time.time() < deadline:
                det = client.get(f"/api/v1/repos/{repo_id}/impact-analyses/{analysis_id}")
                assert det.status_code == 200
                st = det.json()["status"]
                if st == "COMPLETED":
                    break
                assert st not in ("FAILED", "CANCELLED"), det.text
                time.sleep(0.5)
            else:
                pytest.fail("Timed out waiting for live GitHub Stage 7 impact analysis")

            assert det.json()["total_affected_nodes"] >= 3
            assert det.json()["test_recommendations_count"] >= 1

        finally:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except Exception:
                worker.kill()
            with engine.begin() as conn_db:
                for rid in created_repo_ids:
                    conn_db.execute(
                        text("DELETE FROM repositories WHERE id = :id"), {"id": rid}
                    )
                for wid in created_workspace_ids:
                    conn_db.execute(
                        text("DELETE FROM workspaces WHERE id = :id"), {"id": wid}
                    )
                for uid in created_user_ids:
                    conn_db.execute(
                        text("DELETE FROM users WHERE id = :id"), {"id": uid}
                    )
            engine.dispose()
