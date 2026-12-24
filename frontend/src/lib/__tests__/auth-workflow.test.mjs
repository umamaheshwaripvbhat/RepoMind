import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import path from "node:path";

/**
 * Frontend authentication & security workflow verification tests:
 * 1. Verifies zero localStorage/sessionStorage auth token usage across src/.
 * 2. Verifies CSRF Double-Submit header attachment and credentials: "include".
 * 3. Verifies automatic silent refresh & retry behavior when access token expires (401).
 */

const SRC_ROOT = path.resolve(import.meta.dirname, "..", "..");

function walkFiles(dir) {
  const results = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__") continue;
      results.push(...walkFiles(full));
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      results.push(full);
    }
  }
  return results;
}

test("frontend never stores tokens in localStorage or sessionStorage or uses dangerouslySetInnerHTML", () => {
  const files = walkFiles(SRC_ROOT);
  assert.ok(files.length > 5, "Expected frontend source files to exist.");

  for (const file of files) {
    const content = fs.readFileSync(file, "utf-8");
    assert.equal(
      /\blocalStorage\s*(\.\s*[a-zA-Z_]|\[)/.test(content),
      false,
      `Forbidden localStorage access found in ${file}`
    );
    assert.equal(
      /\bsessionStorage\s*(\.\s*[a-zA-Z_]|\[)/.test(content),
      false,
      `Forbidden sessionStorage access found in ${file}`
    );
    assert.equal(
      content.includes("dangerouslySetInnerHTML"),
      false,
      `Forbidden dangerouslySetInnerHTML usage found in ${file}`
    );
  }
});

test("all Stage 1, 2, 3, 4 & 5 frontend routes exist and connect to typed API helpers", () => {
  const expectedRoutes = [
    "app/login/page.tsx",
    "app/register/page.tsx",
    "app/dashboard/page.tsx",
    "app/chat/page.tsx",
    "app/workspaces/page.tsx",
    "app/settings/page.tsx",
    "app/settings/ai/page.tsx",
    "app/settings/security/page.tsx",
    "app/repos/[repoId]/page.tsx",
    "app/repos/[repoId]/explorer/page.tsx",
    "app/repos/[repoId]/search/page.tsx",
  ];
  for (const route of expectedRoutes) {
    const full = path.join(SRC_ROOT, route);
    assert.ok(fs.existsSync(full), `Missing frontend route: ${route}`);
  }

  const apiSource = fs.readFileSync(path.join(SRC_ROOT, "lib/api.ts"), "utf-8");
  assert.ok(apiSource.includes('credentials: "include"'));
  assert.ok(apiSource.includes("X-CSRF-Token"));
  assert.ok(apiSource.includes("/api/v1/auth/register"));
  assert.ok(apiSource.includes("/api/v1/auth/login"));
  assert.ok(apiSource.includes("/api/v1/auth/refresh"));
  assert.ok(apiSource.includes("/api/v1/auth/logout"));
  assert.ok(apiSource.includes("/api/v1/auth/logout-all"));
  assert.ok(apiSource.includes("/api/v1/auth/me"));
  assert.ok(apiSource.includes("/api/v1/workspaces"));
  assert.ok(apiSource.includes("/api/v1/repos/github"));
  assert.ok(apiSource.includes("/api/v1/repos/upload"));
  assert.ok(apiSource.includes("/api/v1/jobs/${jobId}/events"));
  assert.ok(apiSource.includes("/api/v1/jobs/${jobId}/cancel"));
  assert.ok(apiSource.includes("/api/v1/jobs/${jobId}/retry"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/parse"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/parsing-status"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/files/${fileId}/content"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/files/${fileId}/symbols"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/files/${fileId}/chunks"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/files/${fileId}/imports"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/index"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/indexing-status"));
  assert.ok(apiSource.includes("/api/v1/repos/${repoId}/search"));
  assert.ok(apiSource.includes("/api/v1/conversations"));
  assert.ok(apiSource.includes("/api/v1/chat/runs"));
  assert.ok(apiSource.includes("/api/v1/chat/runs/${runId}/events"));
  assert.ok(apiSource.includes("/api/v1/chat/runs/${runId}/cancel"));
  assert.ok(apiSource.includes("/api/v1/chat/runs/${runId}/retry"));
  assert.ok(apiSource.includes("/api/v1/chat/messages/${messageId}/feedback"));
  assert.ok(apiSource.includes("/api/v1/chat/configuration"));
  assert.ok(apiSource.includes("/api/v1/chat/providers"));
});

test("actual apiRequest handles 401 -> CSRF -> refresh -> single retry, failed refresh, and concurrent refresh coalescing", async () => {
  const { apiRequest, ApiClientError, resetApiClientStateForTests } = await import(
    "../api.ts"
  );

  const originalFetch = globalThis.fetch;
  const originalWindow = globalThis.window;

  try {
    // --- Scenario A: 401 -> fetch CSRF -> POST /auth/refresh with X-CSRF-Token -> retry once -> success ---
    resetApiClientStateForTests();
    const callsA = [];
    let accessExpired = true;

    globalThis.fetch = async (url, init = {}) => {
      const pathName = new URL(String(url)).pathname;
      callsA.push({
        path: pathName,
        method: init.method,
        headers: init.headers || {},
        credentials: init.credentials,
      });

      if (pathName === "/api/v1/auth/csrf") {
        return new Response(JSON.stringify({ csrf_token: "csrf_init_111" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (pathName === "/api/v1/auth/refresh") {
        assert.equal(init.method, "POST");
        assert.equal(init.credentials, "include");
        assert.equal(init.headers?.["X-CSRF-Token"], "csrf_init_111");
        accessExpired = false;
        return new Response(
          JSON.stringify({ csrf_token: "csrf_rotated_222", message: "Refreshed" }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (pathName === "/api/v1/auth/me") {
        assert.equal(init.credentials, "include");
        if (accessExpired) {
          return new Response(
            JSON.stringify({
              error: { code: "ACCESS_TOKEN_EXPIRED", message: "Access token expired." },
            }),
            { status: 401, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            user: { email: "ada@example.com" },
            workspaces: [],
            csrf_token: "csrf_rotated_222",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    const me = await apiRequest("/api/v1/auth/me");
    assert.equal(me.user.email, "ada@example.com");
    assert.deepEqual(
      callsA.map((c) => c.path),
      ["/api/v1/auth/me", "/api/v1/auth/csrf", "/api/v1/auth/refresh", "/api/v1/auth/me"]
    );
    // Original request was retried exactly once (2 total calls to /api/v1/auth/me)
    assert.equal(callsA.filter((c) => c.path === "/api/v1/auth/me").length, 2);

    // --- Scenario B: Failed refresh dispatches repomind:session-expired and throws 401 without looping ---
    resetApiClientStateForTests();
    const callsB = [];
    const dispatchedEvents = [];
    globalThis.window = {
      dispatchEvent: (ev) => {
        dispatchedEvents.push(ev.type);
        return true;
      },
    };

    globalThis.fetch = async (url, init = {}) => {
      const pathName = new URL(String(url)).pathname;
      callsB.push({ path: pathName, method: init.method, credentials: init.credentials });
      if (pathName === "/api/v1/auth/csrf") {
        return new Response(JSON.stringify({ csrf_token: "csrf_fail_333" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (pathName === "/api/v1/auth/refresh") {
        return new Response(
          JSON.stringify({
            error: { code: "REFRESH_TOKEN_REVOKED", message: "Session revoked." },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({
          error: { code: "ACCESS_TOKEN_EXPIRED", message: "Access token expired." },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } }
      );
    };

    await assert.rejects(
      () => apiRequest("/api/v1/workspaces"),
      (err) => err instanceof ApiClientError && err.status === 401
    );
    assert.deepEqual(dispatchedEvents, ["repomind:session-expired"]);
    // Never retried /api/v1/workspaces after failed refresh
    assert.equal(callsB.filter((c) => c.path === "/api/v1/workspaces").length, 1);

    // --- Scenario C: Concurrent expired requests coalesce into a SINGLE /auth/refresh call ---
    resetApiClientStateForTests();
    let concurrentExpired = true;
    let refreshCalls = 0;

    globalThis.fetch = async (url) => {
      const pathName = new URL(String(url)).pathname;
      if (pathName === "/api/v1/auth/csrf") {
        return new Response(JSON.stringify({ csrf_token: "csrf_conc_444" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (pathName === "/api/v1/auth/refresh") {
        refreshCalls += 1;
        await new Promise((r) => setTimeout(r, 25));
        concurrentExpired = false;
        return new Response(
          JSON.stringify({ csrf_token: "csrf_conc_555", message: "Refreshed" }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (concurrentExpired) {
        return new Response(
          JSON.stringify({
            error: { code: "ACCESS_TOKEN_EXPIRED", message: "Expired" },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ ok: true, endpoint: pathName }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const [r1, r2, r3] = await Promise.all([
      apiRequest("/api/v1/workspaces"),
      apiRequest("/api/v1/repos"),
      apiRequest("/api/v1/conversations"),
    ]);
    assert.equal(r1.ok, true);
    assert.equal(r2.ok, true);
    assert.equal(r3.ok, true);
    assert.equal(
      refreshCalls,
      1,
      `Expected single coalesced refresh call for 3 concurrent 401s, got ${refreshCalls}`
    );
  } finally {
    globalThis.fetch = originalFetch;
    globalThis.window = originalWindow;
    resetApiClientStateForTests();
  }
});

test("Stage 5 TypeScript chat contracts enforce strict roles, providers, graph expansion, nullable models, and exported ChatEventBase", () => {
  const chatTypes = fs.readFileSync(path.join(SRC_ROOT, "types/chat.ts"), "utf-8");
  assert.ok(chatTypes.includes('export type ChatRole = "user" | "assistant";'));
  assert.equal(chatTypes.includes('"system"'), false);
  assert.ok(chatTypes.includes("enable_reranker?: boolean;"));
  assert.equal(chatTypes.includes("enable_reranker?: boolean | null;"), false);
  assert.ok(chatTypes.includes("enable_graph_expansion?: boolean;"));
  assert.ok(chatTypes.includes("export interface ChatEventBase {"));
  assert.ok(chatTypes.includes("id?: string;"));
  assert.ok(chatTypes.includes("citation_id: string;"));
  assert.ok(chatTypes.includes("chunk_id: string;"));
  assert.equal(chatTypes.includes("chunk_id: string | null;"), false);
  assert.equal(chatTypes.includes("ChatHeartbeatEvent"), false);
  assert.equal(chatTypes.includes('"heartbeat"'), false);

  const metricsBlock = chatTypes.match(/export interface ChatRunMetrics \{[\s\S]*?\}/)?.[0] ?? "";
  assert.ok(metricsBlock.includes("llm_provider: LLMProviderName;"));
  assert.ok(metricsBlock.includes("retrieval_mode: RetrievalMode;"));

  const runBlock = chatTypes.match(/export interface ChatRunResponse \{[\s\S]*?\}/)?.[0] ?? "";
  assert.ok(runBlock.includes("llm_provider: LLMProviderName;"));

  const providerBlock = chatTypes.match(/export interface ChatProviderInfo \{[\s\S]*?\}/)?.[0] ?? "";
  assert.ok(providerBlock.includes("default_model: string | null;"));

  const configBlock = chatTypes.match(/export interface ChatConfiguration \{[\s\S]*?\}/)?.[0] ?? "";
  assert.ok(configBlock.includes("default_model: string | null;"));
});

test("Stage 6 Architecture Graph routes, React Flow canvas, TypeScript types, and Chat toggle are wired cleanly", () => {
  const archPagePath = path.join(SRC_ROOT, "app/repos/[repoId]/architecture/page.tsx");
  const canvasPath = path.join(SRC_ROOT, "components/graph/architecture-canvas.tsx");
  const graphTypesPath = path.join(SRC_ROOT, "types/graph.ts");
  const chatPagePath = path.join(SRC_ROOT, "app/chat/page.tsx");
  const apiPath = path.join(SRC_ROOT, "lib/api.ts");

  assert.ok(fs.existsSync(archPagePath), "Missing /repos/[repoId]/architecture page");
  assert.ok(fs.existsSync(canvasPath), "Missing React Flow ArchitectureCanvas component");
  assert.ok(fs.existsSync(graphTypesPath), "Missing frontend/src/types/graph.ts");

  const graphTypes = fs.readFileSync(graphTypesPath, "utf-8");
  assert.equal(/\bany\b/.test(graphTypes), false, "types/graph.ts must not use `any`");
  for (const sym of [
    "GraphNodeType",
    "GraphRelationshipType",
    "GraphNode",
    "GraphEdge",
    "GraphVersion",
    "GraphBuildStatus",
    "GraphBuildJob",
    "GraphStatistics",
    "GraphOverviewResponse",
    "GraphNodeListResponse",
    "GraphNodeDetailResponse",
    "GraphNeighborResponse",
    "GraphEdgeListResponse",
    "GraphRebuildResponse",
    "GraphExpansionRequest",
    "GraphExpansionResponse",
  ]) {
    assert.ok(graphTypes.includes(sym), `Missing type ${sym} in types/graph.ts`);
  }

  const canvasSrc = fs.readFileSync(canvasPath, "utf-8");
  assert.ok(canvasSrc.includes("@xyflow/react"));
  assert.ok(canvasSrc.includes("MiniMap"));
  assert.ok(canvasSrc.includes("Controls"));

  const archPage = fs.readFileSync(archPagePath, "utf-8");
  assert.ok(archPage.includes("ArchitectureCanvas"));
  assert.ok(archPage.includes("fetchRepositoryGraph"));
  assert.ok(archPage.includes("fetchGraphNodeNeighbors"));
  assert.ok(archPage.includes("triggerGraphRebuild"));

  const chatPage = fs.readFileSync(chatPagePath, "utf-8");
  assert.ok(chatPage.includes("Use Architecture Graph"));
  assert.ok(chatPage.includes("enable_graph_expansion"));
  assert.ok(chatPage.includes("graph_expansion_status"));

  const apiSrc = fs.readFileSync(apiPath, "utf-8");
  for (const endpoint of [
    "/api/v1/repos/${repositoryId}/graph",
    "/api/v1/repos/${repositoryId}/graph/nodes",
    "/api/v1/repos/${repositoryId}/graph/edges",
    "/api/v1/repos/${repositoryId}/graph/statistics",
    "/api/v1/repos/${repositoryId}/graph/rebuild",
    "/api/v1/repos/${repositoryId}/graph/expand",
  ]) {
    assert.ok(apiSrc.includes(endpoint), `Missing Stage 6 API helper for ${endpoint}`);
  }

  // Stage 6.5 regression: deep-link line highlighting across Explorer, Search, Chat & Graph
  const explorerPage = fs.readFileSync(
    path.join(SRC_ROOT, "app/repos/[repoId]/explorer/page.tsx"),
    "utf-8"
  );
  assert.ok(explorerPage.includes('searchParams.get("startLine")'));
  assert.ok(explorerPage.includes('searchParams.get("endLine")'));

  const citePanel = fs.readFileSync(
    path.join(SRC_ROOT, "components/chat/citation-viewer-panel.tsx"),
    "utf-8"
  );
  assert.ok(citePanel.includes("startLine=${citation.start_line}"));

  const searchPage = fs.readFileSync(
    path.join(SRC_ROOT, "app/repos/[repoId]/search/page.tsx"),
    "utf-8"
  );
  assert.ok(searchPage.includes("startLine=${item.start_line}"));
});

test("Stage 7 Change-Impact Analysis types, routes, React Flow canvas, and API helpers are wired cleanly", () => {
  const impactTypesPath = path.join(SRC_ROOT, "types/impact.ts");
  const impactCanvasPath = path.join(SRC_ROOT, "components/impact/impact-graph-canvas.tsx");
  const impactPagePath = path.join(SRC_ROOT, "app/repos/[repoId]/impact/page.tsx");
  const apiPath = path.join(SRC_ROOT, "lib/api.ts");

  assert.ok(fs.existsSync(impactTypesPath), "Missing frontend/src/types/impact.ts");
  assert.ok(fs.existsSync(impactCanvasPath), "Missing impact-graph-canvas.tsx");
  assert.ok(fs.existsSync(impactPagePath), "Missing /repos/[repoId]/impact/page.tsx");

  const typesSrc = fs.readFileSync(impactTypesPath, "utf-8");
  for (const symbol of [
    "GraphNodeType",
    "GraphRelationshipType",
    "GraphResolutionMethod",
    "SymbolType",
    "export type ChangeSourceType",
    "export type ChangeType",
    "export type ImpactAnalysisStatus",
    "export type ImpactLevel",
    "export type ImpactType",
    "export type ImpactGraphNodeRole",
    "export interface ImpactEvidence",
    "export interface ChangeSet",
    "export interface GitDiffImpactAnalysisRequest",
    "export interface ManualSelectionImpactAnalysisRequest",
    "export interface UnifiedDiffImpactAnalysisRequest",
    "export type ImpactAnalysisRequest =",
    "export interface ImpactAnalysisDetailResponse",
    "export interface ChangeImpactItem",
    "export interface ChangeImpactTestRecommendation",
    "export interface ChangeImpactApiEndpoint",
    "export interface ImpactAnalysisProgressEvent",
  ]) {
    assert.ok(typesSrc.includes(symbol), `Missing Stage 7 TypeScript contract: ${symbol}`);
  }
  assert.ok(
    typesSrc.includes("new_file_path: string | null;"),
    "ChangeSetItem.new_file_path must be nullable for DELETED files"
  );
  assert.ok(
    !typesSrc.includes('"test" | string'),
    "ImpactGraphNodeView.role must not contain redundant `| string`"
  );

  const apiSrc = fs.readFileSync(apiPath, "utf-8");
  for (const endpoint of [
    "/api/v1/repos/${repositoryId}/impact-analyses",
    "/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/items",
    "/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/tests",
    "/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/apis",
    "/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/cancel",
    "/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/events",
  ]) {
    assert.ok(apiSrc.includes(endpoint), `Missing Stage 7 API helper for ${endpoint}`);
  }
});
