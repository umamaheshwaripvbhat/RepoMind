import { expect, test, type Page, type Route } from "@playwright/test";

const NOW = "2026-12-24T10:00:00Z";

const WORKSPACE_ID = "ws-stage65-0001";
const REPO_ID = "repo-stage65-0001";
const FILE_AUTH_ID = "file-auth-0001";
const FILE_ROUTES_ID = "file-routes-0002";
const CONV_ID = "conv-stage65-0001";
const RUN_ID = "run-stage65-0001";

const MOCK_USER = {
  id: "user-stage65-0001",
  email: "ada@repomind.dev",
  full_name: "Ada Lovelace",
  is_active: true,
  is_email_verified: true,
  github_connection_status: "not_connected",
  created_at: NOW,
  updated_at: NOW,
};

const MOCK_WORKSPACE = {
  id: WORKSPACE_ID,
  name: "Ada Personal Workspace",
  slug: "ada-personal",
  is_personal: true,
  role: "owner",
  member_count: 1,
  created_at: NOW,
  updated_at: NOW,
};

const MOCK_REPO_SUMMARY = {
  id: REPO_ID,
  workspace_id: WORKSPACE_ID,
  name: "auth-service-demo",
  source_type: "zip",
  source_url: null,
  default_branch: "main",
  commit_sha: "abc1234567890",
  status: "ready",
  file_count: 2,
  total_size_bytes: 2048,
  language_summary: { python: 2 },
  secrets_findings_count: 0,
  parsed_file_count: 2,
  symbol_count: 4,
  chunk_count: 4,
  parsing_error_count: 0,
  embedded_chunk_count: 4,
  current_index_version: "v1-abc12345",
  embedding_model: "BAAI/bge-small-en-v1.5",
  embedding_dimensions: 384,
  vector_index_version: "vec-v1",
  bm25_index_version: "bm25-v1",
  graph_status: "ready",
  current_graph_version: "graph-v1",
  graph_node_count: 4,
  graph_edge_count: 3,
  last_indexed_at: NOW,
  created_at: NOW,
  updated_at: NOW,
  latest_job: {
    id: "job-1",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    job_type: "indexing",
    state: "COMPLETED",
    progress_pct: 100,
    files_discovered: 2,
    files_scanned: 2,
    error_message: null,
    retry_count: 0,
    started_at: NOW,
    completed_at: NOW,
    created_at: NOW,
    updated_at: NOW,
  },
};

const MOCK_FILES = [
  {
    id: FILE_AUTH_ID,
    file_path: "app/auth.py",
    language: "python",
    size_bytes: 820,
    line_count: 26,
    is_excluded: false,
    exclusion_reason: null,
    secrets_redacted_count: 0,
    parser_type: "tree_sitter",
    parse_status: "parsed",
    symbol_count: 2,
    chunk_count: 2,
  },
  {
    id: FILE_ROUTES_ID,
    file_path: "app/routes.py",
    language: "python",
    size_bytes: 640,
    line_count: 18,
    is_excluded: false,
    exclusion_reason: null,
    secrets_redacted_count: 0,
    parser_type: "tree_sitter",
    parse_status: "parsed",
    symbol_count: 2,
    chunk_count: 2,
  },
];

const AUTH_PY_CONTENT = [
  "class AuthService:",
  "    def __init__(self, secret: str) -> None:",
  "        self.secret = secret",
  "",
  "    def verify_token(self, token: str) -> bool:",
  '        return token.startswith("rm_")',
  "",
  "def authenticate_user(email: str, password: str) -> bool:",
  '    """Validate credentials against the auth service."""',
  "    svc = AuthService('configured')",
  "    return svc.verify_token(password)",
].join("\n");

const MOCK_GRAPH_NODES = [
  {
    id: "node-file-auth",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    node_type: "file",
    name: "auth.py",
    qualified_name: "app/auth.py",
    file_id: FILE_AUTH_ID,
    file_path: "app/auth.py",
    language: "python",
    start_line: 1,
    end_line: 11,
    start_column: 0,
    end_column: 0,
    commit_sha: "abc1234567890",
    parser_type: "tree_sitter",
    metadata: {},
    created_at: NOW,
    updated_at: NOW,
  },
  {
    id: "node-cls-auth",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    node_type: "class",
    name: "AuthService",
    qualified_name: "app/auth.py::AuthService",
    file_id: FILE_AUTH_ID,
    file_path: "app/auth.py",
    language: "python",
    start_line: 1,
    end_line: 6,
    start_column: 0,
    end_column: 39,
    commit_sha: "abc1234567890",
    parser_type: "tree_sitter",
    metadata: {},
    created_at: NOW,
    updated_at: NOW,
  },
  {
    id: "node-fn-authenticate",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    node_type: "function",
    name: "authenticate_user",
    qualified_name: "app/auth.py::authenticate_user",
    file_id: FILE_AUTH_ID,
    file_path: "app/auth.py",
    language: "python",
    start_line: 8,
    end_line: 11,
    start_column: 0,
    end_column: 39,
    commit_sha: "abc1234567890",
    parser_type: "tree_sitter",
    metadata: {},
    created_at: NOW,
    updated_at: NOW,
  },
  {
    id: "node-fn-route-login",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    node_type: "function",
    name: "login_handler",
    qualified_name: "app/routes.py::login_handler",
    file_id: FILE_ROUTES_ID,
    file_path: "app/routes.py",
    language: "python",
    start_line: 4,
    end_line: 10,
    start_column: 0,
    end_column: 32,
    commit_sha: "abc1234567890",
    parser_type: "tree_sitter",
    metadata: {},
    created_at: NOW,
    updated_at: NOW,
  },
];

const MOCK_GRAPH_EDGES = [
  {
    id: "edge-contains-1",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    source_node_id: "node-file-auth",
    target_node_id: "node-cls-auth",
    relation_type: "CONTAINS",
    confidence: 1.0,
    resolution_method: "static_verified",
    source_file_path: "app/auth.py",
    source_line: 1,
    metadata: {},
    created_at: NOW,
  },
  {
    id: "edge-calls-1",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    source_node_id: "node-fn-route-login",
    target_node_id: "node-fn-authenticate",
    relation_type: "CALLS",
    confidence: 0.92,
    resolution_method: "static_verified",
    source_file_path: "app/routes.py",
    source_line: 7,
    metadata: { callee: "authenticate_user" },
    created_at: NOW,
  },
  {
    id: "edge-refs-1",
    repository_id: REPO_ID,
    workspace_id: WORKSPACE_ID,
    graph_version_id: "gver-1",
    source_node_id: "node-fn-authenticate",
    target_node_id: "node-cls-auth",
    relation_type: "REFERENCES",
    confidence: 0.85,
    resolution_method: "inferred",
    source_file_path: "app/auth.py",
    source_line: 10,
    metadata: {},
    created_at: NOW,
  },
];

interface MockBackendState {
  authenticated: boolean;
  repos: Array<typeof MOCK_REPO_SUMMARY>;
  failReposList: boolean;
  emptyGraph: boolean;
  failGraphOverview: boolean;
  lastSearchPayload: Record<string, unknown> | null;
  lastChatRunPayload: Record<string, unknown> | null;
  rebuildCalls: number;
  neighborsCalls: number;
  conversations: Array<Record<string, unknown>>;
}

function createInitialState(authenticated = true): MockBackendState {
  return {
    authenticated,
    repos: [MOCK_REPO_SUMMARY],
    failReposList: false,
    emptyGraph: false,
    failGraphOverview: false,
    lastSearchPayload: null,
    lastChatRunPayload: null,
    rebuildCalls: 0,
    neighborsCalls: 0,
    conversations: [],
  };
}

async function fulfillJson(
  route: Route,
  body: unknown,
  status = 200
): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: {
      "access-control-allow-origin": route.request().headers()["origin"] || "*",
      "access-control-allow-credentials": "true",
    },
    body: JSON.stringify(body),
  });
}

async function installApiRouter(
  page: Page,
  state: MockBackendState
): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    if (method === "OPTIONS") {
      await route.fulfill({
        status: 204,
        headers: {
          "access-control-allow-origin": req.headers()["origin"] || "*",
          "access-control-allow-credentials": "true",
          "access-control-allow-methods": "GET,POST,PATCH,DELETE,OPTIONS",
          "access-control-allow-headers":
            "Content-Type,X-CSRF-Token,Last-Event-ID",
        },
      });
      return;
    }

    if (path === "/api/v1/auth/csrf" && method === "GET") {
      await fulfillJson(route, { csrf_token: "csrf-e2e-token-123" });
      return;
    }

    if (path === "/api/v1/auth/login" && method === "POST") {
      const body = req.postDataJSON() as { email?: string; password?: string };
      if (body.password === "WrongPass!1") {
        await fulfillJson(
          route,
          {
            error: {
              code: "invalid_credentials",
              message: "Invalid email or password.",
            },
          },
          401
        );
        return;
      }
      state.authenticated = true;
      await fulfillJson(route, {
        user: MOCK_USER,
        workspaces: [MOCK_WORKSPACE],
        csrf_token: "csrf-e2e-token-123",
        message: "Signed in successfully.",
      });
      return;
    }

    if (path === "/api/v1/auth/logout" && method === "POST") {
      state.authenticated = false;
      await fulfillJson(route, { message: "Logged out." });
      return;
    }

    if (path === "/api/v1/auth/me" && method === "GET") {
      if (!state.authenticated) {
        await fulfillJson(
          route,
          { error: { code: "unauthorized", message: "Not authenticated." } },
          401
        );
        return;
      }
      await fulfillJson(route, {
        user: MOCK_USER,
        workspaces: [MOCK_WORKSPACE],
        active_sessions_count: 1,
        csrf_token: "csrf-e2e-token-123",
      });
      return;
    }

    // Repositories list
    if (path === "/api/v1/repos" && method === "GET") {
      if (state.failReposList) {
        await fulfillJson(
          route,
          {
            error: {
              code: "service_unavailable",
              message: "Repository service temporarily unavailable.",
            },
          },
          503
        );
        return;
      }
      await fulfillJson(route, state.repos);
      return;
    }

    // ZIP upload
    if (path === "/api/v1/repos/upload" && method === "POST") {
      const uploadedRepo = {
        ...MOCK_REPO_SUMMARY,
        id: "repo-uploaded-zip-0002",
        name: "uploaded-sample-zip",
        status: "ready_for_parsing",
        latest_job: {
          ...MOCK_REPO_SUMMARY.latest_job,
          id: "job-zip-2",
          repository_id: "repo-uploaded-zip-0002",
          state: "COMPLETED",
        },
      };
      state.repos = [uploadedRepo, ...state.repos];
      await fulfillJson(
        route,
        {
          repository: uploadedRepo,
          job: uploadedRepo.latest_job,
          message: "ZIP archive uploaded and ingestion queued.",
        },
        201
      );
      return;
    }

    // Repository detail
    if (path === `/api/v1/repos/${REPO_ID}` && method === "GET") {
      await fulfillJson(route, {
        ...MOCK_REPO_SUMMARY,
        recent_jobs: [MOCK_REPO_SUMMARY.latest_job],
      });
      return;
    }

    // Indexing status
    if (
      path === `/api/v1/repos/${REPO_ID}/indexing-status` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        repository_id: REPO_ID,
        repository_status: "ready",
        chunk_index_version: "chunk-v1",
        current_index_version: "v1-abc12345",
        configured_embedding_model: "BAAI/bge-small-en-v1.5",
        configured_embedding_model_version: "1.5",
        configured_embedding_dim: 384,
        embedding_model: "BAAI/bge-small-en-v1.5",
        embedding_model_version: "1.5",
        embedding_dim: 384,
        embedding_dimensions: 384,
        vector_index_version: "vec-v1",
        bm25_index_version: "bm25-v1",
        chunk_count: 4,
        embedded_chunk_count: 4,
        bm25_available: true,
        reranker_model: "cross-encoder/ms-marco-MiniLM-L-6-v2",
        reindex_required: false,
        reindex_reason: null,
        last_indexed_at: NOW,
        latest_indexing_job: MOCK_REPO_SUMMARY.latest_job,
      });
      return;
    }

    // Search endpoint
    if (path === `/api/v1/repos/${REPO_ID}/search` && method === "POST") {
      const payload = req.postDataJSON() as Record<string, unknown>;
      state.lastSearchPayload = payload;
      const query = String(payload.query || "");
      const mode = String(payload.mode || "hybrid_reranked");

      if (query.toLowerCase().includes("no_matches_xyz")) {
        await fulfillJson(route, {
          query,
          mode,
          effective_mode: mode,
          reranker_applied: false,
          results: [],
          candidate_count: 0,
          latency_ms: 4.2,
          timings_ms: { embed_ms: 1.0, vector_ms: 1.1, bm25_ms: 1.2, rerank_ms: 0 },
          warnings: [],
          embedding_model: "BAAI/bge-small-en-v1.5",
          embedding_dimensions: 384,
          vector_index_version: "vec-v1",
          bm25_index_version: "bm25-v1",
        });
        return;
      }

      await fulfillJson(route, {
        query,
        mode,
        effective_mode: mode,
        reranker_applied: mode === "hybrid_reranked",
        timings_ms: { embed_ms: 4.1, vector_ms: 5.2, bm25_ms: 3.1, rerank_ms: 6.0 },
        warnings: [],
        results: [
          {
            chunk_id: "chunk-auth-1",
            file_id: FILE_AUTH_ID,
            file_path: "app/auth.py",
            language: "python",
            symbol_name: "authenticate_user",
            parent_symbol: null,
            chunk_type: "function",
            start_line: 8,
            end_line: 11,
            content:
              "def authenticate_user(email: str, password: str) -> bool:\n    svc = AuthService('configured')\n    return svc.verify_token(password)",
            token_count: 34,
            citation_location: "app/auth.py:8-11",
            contains_redacted_secrets: false,
            rank: 1,
            retrieval_sources:
              mode === "bm25"
                ? ["bm25"]
                : mode === "vector"
                  ? ["vector"]
                  : ["vector", "bm25"],
            dense_score: mode === "bm25" ? null : 0.9142,
            bm25_score: mode === "vector" ? null : 6.42,
            rrf_score: 0.03279,
            rerank_score: mode === "hybrid_reranked" ? 8.15 : null,
            vector_rank: mode === "bm25" ? null : 1,
            bm25_rank: mode === "vector" ? null : 1,
          },
        ],
        candidate_count: 4,
        latency_ms: 18.4,
        embedding_model: "BAAI/bge-small-en-v1.5",
        embedding_dimensions: 384,
        vector_index_version: "vec-v1",
        bm25_index_version: "bm25-v1",
      });
      return;
    }

    // Parsing status & explorer endpoints
    if (
      (path === `/api/v1/repos/${REPO_ID}/parsing-status` ||
        path === `/api/v1/repos/${REPO_ID}/parsing/status`) &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        repository_id: REPO_ID,
        repository_status: "ready",
        parsed_file_count: 2,
        total_file_count: 2,
        symbol_count: 4,
        chunk_count: 4,
        parsing_error_count: 0,
        latest_parsing_job: MOCK_REPO_SUMMARY.latest_job,
      });
      return;
    }

    if (path === `/api/v1/repos/${REPO_ID}/files` && method === "GET") {
      await fulfillJson(route, MOCK_FILES);
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/files/${FILE_AUTH_ID}/content` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        file_id: FILE_AUTH_ID,
        file_path: "app/auth.py",
        language: "python",
        line_count: 11,
        content: AUTH_PY_CONTENT,
        is_excluded: false,
        secrets_redacted_count: 0,
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/files/${FILE_AUTH_ID}/symbols` &&
      method === "GET"
    ) {
      await fulfillJson(route, [
        {
          id: "sym-1",
          repository_id: REPO_ID,
          file_id: FILE_AUTH_ID,
          name: "authenticate_user",
          qualified_name: "app/auth.py::authenticate_user",
          symbol_type: "function",
          language: "python",
          parent_symbol_id: null,
          start_line: 8,
          end_line: 11,
          start_column: 0,
          end_column: 39,
          signature: "def authenticate_user(email: str, password: str) -> bool",
          content_hash: "hash-sym-1",
        },
      ]);
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/files/${FILE_AUTH_ID}/chunks` &&
      method === "GET"
    ) {
      await fulfillJson(route, []);
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/files/${FILE_AUTH_ID}/imports` &&
      method === "GET"
    ) {
      await fulfillJson(route, []);
      return;
    }

    // Chat config & conversations
    if (path === "/api/v1/chat/configuration" && method === "GET") {
      await fulfillJson(route, {
        default_provider: "gemini",
        default_model: "gemini-3.5-flash-lite",
        fallback_providers: ["openai"],
        default_retrieval_mode: "hybrid_reranked",
        default_top_k: 6,
        default_context_token_budget: 4500,
        graph_expansion_available: true,
        providers: [
          {
            provider: "gemini",
            display_name: "Google Gemini",
            configured: true,
            default_model: "gemini-3.5-flash-lite",
            status_message: "Configured via server GEMINI_API_KEY",
          },
          {
            provider: "openai",
            display_name: "OpenAI",
            configured: false,
            default_model: null,
            status_message: "OPENAI_API_KEY is not set",
          },
          {
            provider: "ollama",
            display_name: "Ollama (Local)",
            configured: false,
            default_model: null,
            status_message: "OLLAMA_MODEL is not set",
          },
        ],
      });
      return;
    }

    if (path === "/api/v1/conversations" && method === "GET") {
      await fulfillJson(route, state.conversations);
      return;
    }

    if (path === "/api/v1/chat/runs" && method === "POST") {
      const payload = req.postDataJSON() as Record<string, unknown>;
      state.lastChatRunPayload = payload;
      const question = String(payload.question || "");
      const graphEnabled = Boolean(
        (payload.retrieval_settings as Record<string, unknown> | undefined)
          ?.enable_graph_expansion
      );
      const citation = {
        id: "cit-db-1",
        citation_id: "E1",
        chunk_id: "chunk-auth-1",
        repository_id: REPO_ID,
        file_id: FILE_AUTH_ID,
        file_path: "app/auth.py",
        symbol_name: "authenticate_user",
        language: "python",
        start_line: 8,
        end_line: 11,
        snippet:
          "def authenticate_user(email: str, password: str) -> bool:\n    svc = AuthService('configured')\n    return svc.verify_token(password)",
        commit_sha: "abc1234567890",
        chunk_index_version: "chunk-v1",
        rank: 1,
        is_referenced_in_answer: true,
        citation_location: "app/auth.py:8-11",
      };

      const runMetrics = {
        run_id: RUN_ID,
        llm_provider: "gemini",
        llm_model: "gemini-3.5-flash-lite",
        retrieval_mode: "hybrid_reranked",
        retrieved_chunk_count: 2,
        context_chunk_count: 2,
        token_usage: {
          input_tokens: 420,
          output_tokens: 45,
          total_tokens: 465,
          source: "provider_reported",
        },
        retrieval_latency_ms: 19.2,
        generation_latency_ms: 185.2,
        total_duration_ms: 210.5,
        estimated_cost_usd: 0.0001,
        provider_error_count: 0,
        original_retrieved_chunk_count: 1,
        graph_expanded_chunk_count: graphEnabled ? 1 : 0,
        graph_traversal_latency_ms: graphEnabled ? 6.1 : null,
        graph_nodes_visited: graphEnabled ? 3 : 0,
        graph_edges_traversed: graphEnabled ? 2 : 0,
        graph_expansion_status: graphEnabled ? "applied" : "disabled",
        graph_version_used: graphEnabled ? "graph-v1" : null,
        graph_warnings: [],
      };

      const convDetail = {
        id: CONV_ID,
        workspace_id: WORKSPACE_ID,
        repository_id: REPO_ID,
        user_id: MOCK_USER.id,
        title: question.slice(0, 60),
        message_count: 2,
        last_message_at: NOW,
        created_at: NOW,
        updated_at: NOW,
        messages: [
          {
            id: "msg-user-1",
            conversation_id: CONV_ID,
            run_id: RUN_ID,
            role: "user",
            content: question,
            is_partial: false,
            citations: [],
            metrics: null,
            feedback: null,
            created_at: NOW,
          },
          {
            id: "msg-assistant-1",
            conversation_id: CONV_ID,
            run_id: RUN_ID,
            role: "assistant",
            content:
              "User credentials are validated by `authenticate_user` [E1], which delegates token verification to `AuthService.verify_token`.",
            is_partial: false,
            citations: [citation],
            metrics: runMetrics,
            feedback: null,
            created_at: NOW,
          },
        ],
      };

      state.conversations = [
        {
          id: CONV_ID,
          workspace_id: WORKSPACE_ID,
          repository_id: REPO_ID,
          user_id: MOCK_USER.id,
          title: convDetail.title,
          message_count: 2,
          last_message_at: NOW,
          created_at: NOW,
          updated_at: NOW,
        },
      ];
      (state as unknown as Record<string, unknown>)._convDetail = convDetail;

      await fulfillJson(
        route,
        {
          id: RUN_ID,
          conversation_id: CONV_ID,
          repository_id: REPO_ID,
          workspace_id: WORKSPACE_ID,
          user_message_id: "msg-user-1",
          assistant_message_id: null,
          status: "QUEUED",
          trace_id: "trace-e2e-1",
          llm_provider: "gemini",
          llm_model: "gemini-3.5-flash-lite",
          fallback_used: false,
          fallback_from_provider: null,
          first_token_emitted: false,
          retrieval_config:
            (payload.retrieval_settings as Record<string, unknown>) || {},
          commit_sha: "abc1234567890",
          chunk_index_version: "chunk-v1",
          vector_index_version: "vec-v1",
          bm25_index_version: "bm25-v1",
          error_code: null,
          error_message: null,
          retry_count: 0,
          events_url: `/api/v1/chat/runs/${RUN_ID}/events`,
          metrics: null,
          started_at: NOW,
          completed_at: null,
          cancelled_at: null,
          created_at: NOW,
        },
        202
      );
      return;
    }

    if (path === `/api/v1/chat/runs/${RUN_ID}/events` && method === "GET") {
      const citation = {
        id: "cit-db-1",
        citation_id: "E1",
        chunk_id: "chunk-auth-1",
        repository_id: REPO_ID,
        file_id: FILE_AUTH_ID,
        file_path: "app/auth.py",
        symbol_name: "authenticate_user",
        language: "python",
        start_line: 8,
        end_line: 11,
        snippet:
          "def authenticate_user(email: str, password: str) -> bool:\n    svc = AuthService('configured')\n    return svc.verify_token(password)",
        commit_sha: "abc1234567890",
        chunk_index_version: "chunk-v1",
        rank: 1,
        is_referenced_in_answer: true,
        citation_location: "app/auth.py:8-11",
      };

      const sseBody = [
        `id: 1-0\nevent: status\ndata: ${JSON.stringify({
          event_id: "1-0",
          sequence: 1,
          run_id: RUN_ID,
          conversation_id: CONV_ID,
          type: "status",
          status: "RUNNING",
          stage: "retrieving",
          message: "Retrieving relevant code chunks...",
          timestamp: NOW,
        })}\n\n`,
        `id: 2-0\nevent: citations\ndata: ${JSON.stringify({
          event_id: "2-0",
          sequence: 2,
          run_id: RUN_ID,
          conversation_id: CONV_ID,
          type: "citations",
          citations: [citation],
          timestamp: NOW,
        })}\n\n`,
        `id: 3-0\nevent: token\ndata: ${JSON.stringify({
          event_id: "3-0",
          sequence: 3,
          run_id: RUN_ID,
          conversation_id: CONV_ID,
          type: "token",
          delta:
            "User credentials are validated by `authenticate_user` [E1], which delegates token verification to `AuthService.verify_token`.",
          timestamp: NOW,
        })}\n\n`,
        `id: 4-0\nevent: done\ndata: ${JSON.stringify({
          event_id: "4-0",
          sequence: 4,
          run_id: RUN_ID,
          conversation_id: CONV_ID,
          type: "done",
          status: "COMPLETED",
          message_id: "msg-assistant-1",
          timestamp: NOW,
        })}\n\n`,
      ].join("");

      await route.fulfill({
        status: 200,
        headers: {
          "content-type": "text/event-stream; charset=utf-8",
          "cache-control": "no-cache",
          "access-control-allow-origin": req.headers()["origin"] || "*",
          "access-control-allow-credentials": "true",
        },
        body: sseBody,
      });
      return;
    }

    if (path === `/api/v1/conversations/${CONV_ID}` && method === "GET") {
      await fulfillJson(
        route,
        (state as unknown as Record<string, unknown>)._convDetail
      );
      return;
    }

    // Architecture Graph endpoints
    if (path === `/api/v1/repos/${REPO_ID}/graph` && method === "GET") {
      if (state.failGraphOverview) {
        await fulfillJson(
          route,
          {
            error: {
              code: "graph_unavailable",
              message: "Architecture graph store unavailable.",
            },
          },
          503
        );
        return;
      }

      if (state.emptyGraph) {
        await fulfillJson(route, {
          repository_id: REPO_ID,
          repository_name: "auth-service-demo",
          graph_status: "not_built",
          graph_available: false,
          current_version: null,
          statistics: null,
          latest_build_job: null,
        });
        return;
      }

      await fulfillJson(route, {
        repository_id: REPO_ID,
        repository_name: "auth-service-demo",
        graph_status: "ready",
        graph_available: true,
        current_version: {
          id: "gver-1",
          repository_id: REPO_ID,
          workspace_id: WORKSPACE_ID,
          source_revision: "abc1234567890",
          graph_schema_version: "1.0",
          build_status: "published",
          node_count: MOCK_GRAPH_NODES.length,
          edge_count: MOCK_GRAPH_EDGES.length,
          is_current: true,
          build_duration_ms: 142,
          created_at: NOW,
          published_at: NOW,
        },
        statistics: {
          graph_version_id: "gver-1",
          source_revision: "abc1234567890",
          total_nodes: MOCK_GRAPH_NODES.length,
          total_edges: MOCK_GRAPH_EDGES.length,
          node_counts_by_type: { file: 1, class: 1, function: 2 },
          edge_counts_by_type: { CONTAINS: 1, CALLS: 1, REFERENCES: 1 },
          edge_counts_by_resolution: { static_verified: 2, inferred: 1 },
          unresolved_relationship_count: 0,
          build_duration_ms: 142,
          published_at: NOW,
        },
        latest_build_job: null,
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/graph/nodes` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        graph_version_id: "gver-1",
        total: MOCK_GRAPH_NODES.length,
        has_more: false,
        items: MOCK_GRAPH_NODES,
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/graph/edges` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        graph_version_id: "gver-1",
        total: MOCK_GRAPH_EDGES.length,
        has_more: false,
        items: MOCK_GRAPH_EDGES,
      });
      return;
    }

    if (
      path.startsWith(`/api/v1/repos/${REPO_ID}/graph/nodes/`) &&
      path.endsWith("/neighbors") &&
      method === "GET"
    ) {
      state.neighborsCalls += 1;
      const nodeId = path.split("/").slice(-2)[0];
      const center =
        MOCK_GRAPH_NODES.find((n) => n.id === nodeId) || MOCK_GRAPH_NODES[2];
      await fulfillJson(route, {
        graph_version_id: "gver-1",
        center_node: center,
        nodes: MOCK_GRAPH_NODES,
        edges: MOCK_GRAPH_EDGES,
        depth_by_node_id: {
          [center.id]: 0,
          "node-cls-auth": 1,
          "node-fn-route-login": 1,
          "node-file-auth": 2,
        },
        truncated: false,
      });
      return;
    }

    if (
      path.startsWith(`/api/v1/repos/${REPO_ID}/graph/nodes/`) &&
      method === "GET"
    ) {
      const nodeId = path.split("/").pop() || "";
      const node =
        MOCK_GRAPH_NODES.find((n) => n.id === nodeId) || MOCK_GRAPH_NODES[0];
      await fulfillJson(route, {
        node,
        incoming_edges: MOCK_GRAPH_EDGES.filter(
          (e) => e.target_node_id === node.id
        ),
        outgoing_edges: MOCK_GRAPH_EDGES.filter(
          (e) => e.source_node_id === node.id
        ),
        connected_nodes: MOCK_GRAPH_NODES.filter((n) => n.id !== node.id),
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/graph/rebuild` &&
      method === "POST"
    ) {
      state.rebuildCalls += 1;
      await fulfillJson(
        route,
        {
          job: {
            id: "graph-job-2",
            repository_id: REPO_ID,
            workspace_id: WORKSPACE_ID,
            status: "COMPLETED",
            progress_pct: 100,
            current_stage: "COMPLETED",
            error_message: null,
            started_at: NOW,
            completed_at: NOW,
            created_at: NOW,
            updated_at: NOW,
          },
          message: "Architecture graph rebuild queued successfully.",
        },
        202
      );
      return;
    }

    // Stage 7 Change-Impact Analysis endpoints
    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        repository_id: REPO_ID,
        total: 0,
        limit: 20,
        offset: 0,
        has_more: false,
        items: [],
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses` &&
      method === "POST"
    ) {
      await fulfillJson(
        route,
        {
          id: "impact-run-1",
          repository_id: REPO_ID,
          workspace_id: WORKSPACE_ID,
          created_by: MOCK_USER.id,
          status: "COMPLETED",
          current_stage: "COMPLETED",
          progress_pct: 100,
          analysis_type: "manual_selection",
          base_revision: null,
          target_revision: "abc1234567890",
          base_graph_version_id: null,
          target_graph_version_id: "gver-1",
          total_changed_files: 1,
          total_changed_symbols: 1,
          total_affected_nodes: 2,
          total_affected_files: 2,
          total_affected_modules: 1,
          direct_impact_count: 1,
          indirect_impact_count: 1,
          critical_impact_count: 1,
          high_impact_count: 1,
          medium_impact_count: 0,
          low_impact_count: 0,
          unresolved_count: 0,
          test_recommendations_count: 1,
          api_endpoints_count: 1,
          nodes_visited: 4,
          edges_traversed: 3,
          analysis_duration_ms: 42,
          summary:
            "Analyzed 1 changed file(s) and 1 changed symbol(s) in auth-service-demo. Identified 2 affected component(s).",
          warnings: [
            "Analysis uses a manually supplied change set (not a full Git revision diff).",
          ],
          error_code: null,
          error_message: null,
          events_url: `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1/events`,
          started_at: NOW,
          completed_at: NOW,
          cancelled_at: null,
          created_at: NOW,
          updated_at: NOW,
        },
        202
      );
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        id: "impact-run-1",
        repository_id: REPO_ID,
        workspace_id: WORKSPACE_ID,
        created_by: MOCK_USER.id,
        status: "COMPLETED",
        current_stage: "COMPLETED",
        progress_pct: 100,
        analysis_type: "manual_selection",
        base_revision: null,
        target_revision: "abc1234567890",
        base_graph_version_id: null,
        target_graph_version_id: "gver-1",
        total_changed_files: 1,
        total_changed_symbols: 1,
        total_affected_nodes: 2,
        total_affected_files: 2,
        total_affected_modules: 1,
        direct_impact_count: 1,
        indirect_impact_count: 1,
        critical_impact_count: 1,
        high_impact_count: 1,
        medium_impact_count: 0,
        low_impact_count: 0,
        unresolved_count: 0,
        test_recommendations_count: 1,
        api_endpoints_count: 1,
        nodes_visited: 4,
        edges_traversed: 3,
        analysis_duration_ms: 42,
        summary:
          "Analyzed 1 changed file(s) and 1 changed symbol(s) in auth-service-demo. Identified 2 affected component(s).",
        warnings: [
          "Analysis uses a manually supplied change set (not a full Git revision diff).",
        ],
        error_code: null,
        error_message: null,
        events_url: `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1/events`,
        started_at: NOW,
        completed_at: NOW,
        cancelled_at: null,
        created_at: NOW,
        updated_at: NOW,
        repository_name: "auth-service-demo",
        target_graph_version_key: "gver-v1",
        base_graph_version_key: null,
        change_set_metadata: {},
        stage_timings_ms: { total_ms: 42 },
        ai_explanation: null,
        ai_explanation_metadata: { status: "disabled" },
        scoring_methodology: "Deterministic static dependency score (0-100).",
        static_analysis_disclaimer:
          "Static AST and dependency graph analysis cannot prove runtime execution.",
        graph_nodes: [
          {
            id: "node-fn-authenticate",
            name: "authenticate_user",
            qualified_name: "app/auth.py::authenticate_user",
            node_type: "function",
            role: "seed",
            impact_level: null,
            impact_score: null,
            confidence: 1.0,
            depth: 0,
            file_id: FILE_AUTH_ID,
            file_path: "app/auth.py",
            start_line: 8,
            end_line: 11,
          },
          {
            id: "node-fn-route-login",
            name: "login_handler",
            qualified_name: "app/routes.py::login_handler",
            node_type: "function",
            role: "direct",
            impact_level: "CRITICAL",
            impact_score: 82.5,
            confidence: 0.92,
            depth: 1,
            file_id: FILE_ROUTES_ID,
            file_path: "app/routes.py",
            start_line: 4,
            end_line: 10,
          },
        ],
        graph_edges: [
          {
            id: "edge-calls-1",
            source_node_id: "node-fn-route-login",
            target_node_id: "node-fn-authenticate",
            relation_type: "CALLS",
            confidence: 0.92,
            resolution_method: "static_imported_symbol",
            source_file_path: "app/routes.py",
            source_line: 7,
          },
        ],
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1/items` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        analysis_id: "impact-run-1",
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
        items: [
          {
            id: "item-1",
            analysis_id: "impact-run-1",
            affected_node_id: "node-fn-route-login",
            affected_file_id: FILE_ROUTES_ID,
            entity_name: "login_handler",
            qualified_name: "app/routes.py::login_handler",
            node_type: "function",
            file_path: "app/routes.py",
            language: "python",
            start_line: 4,
            end_line: 10,
            impact_level: "CRITICAL",
            impact_type: "direct",
            impact_score: 82.5,
            confidence: 0.92,
            traversal_depth: 1,
            primary_relationship_type: "CALLS",
            relationship_path: [
              {
                source_node_id: "node-fn-route-login",
                source_name: "login_handler",
                source_type: "function",
                target_node_id: "node-fn-authenticate",
                target_name: "authenticate_user",
                target_type: "function",
                relation_type: "CALLS",
                confidence: 0.92,
                resolution_method: "static_imported_symbol",
                source_file_path: "app/routes.py",
                source_line: 7,
              },
            ],
            alternate_paths: [],
            evidence: {
              graph_version: "gver-v1",
              seed_node_id: "node-fn-authenticate",
              seed_qualified_name: "app/auth.py::authenticate_user",
              source_file_path: "app/routes.py",
              source_line: 4,
              resolution_methods: ["static_imported_symbol"],
              path_count: 1,
              is_public_interface: true,
              snippet_preview: null,
              extra: {},
            },
            explanation:
              "Changing authenticate_user may directly affect login_handler because login_handler has a CALLS relationship to authenticate_user.",
            created_at: NOW,
          },
        ],
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1/tests` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        analysis_id: "impact-run-1",
        total: 1,
        message: null,
        items: [
          {
            id: "test-rec-1",
            analysis_id: "impact-run-1",
            test_file_id: null,
            test_file_path: "tests/test_auth.py",
            test_name: "tests/test_auth.py::test_login_handler",
            recommendation_type: "DIRECT_TEST_CANDIDATE",
            confidence: 0.9,
            evidence: {
              graph_version: "gver-v1",
              seed_node_id: "node-fn-authenticate",
              seed_qualified_name: "app/auth.py::authenticate_user",
              source_file_path: "tests/test_auth.py",
              source_line: 3,
              resolution_methods: ["static_imported_symbol"],
              path_count: 1,
              is_public_interface: false,
              snippet_preview: null,
              extra: {},
            },
            reason:
              "Test symbol test_login_handler has a CALLS relationship to authenticate_user.",
            created_at: NOW,
          },
        ],
      });
      return;
    }

    if (
      path === `/api/v1/repos/${REPO_ID}/impact-analyses/impact-run-1/apis` &&
      method === "GET"
    ) {
      await fulfillJson(route, {
        analysis_id: "impact-run-1",
        total: 1,
        discovery_note: "Static FastAPI/Express endpoint discovery.",
        items: [
          {
            id: "api-ep-1",
            analysis_id: "impact-run-1",
            affected_node_id: "node-fn-route-login",
            http_method: "POST",
            route_path: "/login",
            interface_change_type: "dependency_only_change",
            source_file_id: FILE_ROUTES_ID,
            source_file_path: "app/routes.py",
            start_line: 4,
            end_line: 10,
            related_symbol: "login_handler",
            confidence: 0.92,
            relationship_path: [],
            evidence: {
              graph_version: "gver-v1",
              seed_node_id: null,
              seed_qualified_name: null,
              source_file_path: "app/routes.py",
              source_line: 4,
              resolution_methods: ["static_fastapi_decorator"],
              path_count: 1,
              is_public_interface: true,
              snippet_preview: '@router.post("/login")',
              extra: {},
            },
            created_at: NOW,
          },
        ],
      });
      return;
    }

    await fulfillJson(
      route,
      { error: { code: "not_found", message: `Unhandled mock route: ${path}` } },
      404
    );
  });
}

test.describe("RepoMind Stage 6.5 Browser-Level E2E Verification", () => {
  test("1. Login error state, successful login, dashboard load, and logout", async ({
    page,
  }) => {
    const state = createInitialState(false);
    await installApiRouter(page, state);

    await page.goto("/login");
    await expect(
      page.getByRole("heading", { name: "Welcome back" })
    ).toBeVisible();

    // Error state: invalid credentials
    await page.getByLabel("Email Address").fill("ada@repomind.dev");
    await page.getByLabel("Password", { exact: true }).fill("WrongPass!1");
    await page.getByRole("button", { name: "Sign In" }).click();
    await expect(
      page.getByText("Invalid email or password.")
    ).toBeVisible();

    // Valid login -> redirects to /dashboard
    await page.getByLabel("Password", { exact: true }).fill("CorrectPass!1");
    await page.getByRole("button", { name: "Sign In" }).click();

    await page.waitForURL("**/dashboard");
    await expect(
      page.getByRole("heading", { name: "Repository Dashboard" })
    ).toBeVisible();
    await expect(page.getByText("auth-service-demo")).toBeVisible();

    // Logout via profile menu
    await page.getByRole("button", { name: /Ada Lovelace/i }).click();
    await page.getByRole("button", { name: "Sign Out" }).click();
    await page.waitForURL(/\/login/);
  });

  test("2. Dashboard empty state, error state, ZIP upload dialog, and repository navigation", async ({
    page,
  }) => {
    const state = createInitialState(true);
    state.failReposList = true;
    await installApiRouter(page, state);

    // Error state
    await page.goto("/dashboard");
    await expect(
      page.getByText("Repository service temporarily unavailable.")
    ).toBeVisible();

    // Empty state
    state.failReposList = false;
    state.repos = [];
    await page.getByRole("button", { name: "Refresh repositories" }).click();
    await expect(page.getByText(/No repositories/i)).toBeVisible();

    // ZIP upload dialog
    await page.getByRole("button", { name: /Upload ZIP/i }).first().click();
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles({
      name: "uploaded-sample-zip.zip",
      mimeType: "application/zip",
      buffer: Buffer.from("PK\x05\x06" + "\x00".repeat(18)),
    });
    await page
      .getByRole("button", { name: /Upload & Start Ingestion/i })
      .click();

    await expect(page.getByText("uploaded-sample-zip").first()).toBeVisible();
    await expect(
      page.getByText(/Queued ingestion for "uploaded-sample-zip"/i)
    ).toBeVisible();
  });

  test("3. Search Playground submission, mode filtering, results, and empty state", async ({
    page,
  }) => {
    const state = createInitialState(true);
    await installApiRouter(page, state);

    await page.goto(`/repos/${REPO_ID}/search`);
    await expect(page.getByText("Search Playground").first()).toBeVisible();

    // Switch retrieval mode to BM25S Only
    await page.getByRole("button", { name: /BM25S Only/i }).click();
    await page
      .getByPlaceholder(/Ask in natural language or enter an exact function/i)
      .fill("authenticate_user");
    await page.getByRole("button", { name: /Run Search/i }).click();

    await expect(page.getByText("app/auth.py").first()).toBeVisible();
    await expect(page.getByText("authenticate_user").first()).toBeVisible();
    expect(state.lastSearchPayload?.mode).toBe("bm25");
    if (process.env.CAPTURE_SCREENSHOTS === "1") {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(250);
      await page.screenshot({ path: "../docs/screenshots/04-search-playground.png" });
    }

    // Empty result state
    await page
      .getByPlaceholder(/Ask in natural language or enter an exact function/i)
      .fill("no_matches_xyz");
    await page.getByRole("button", { name: /Run Search/i }).click();
    await expect(
      page.getByText(/No matching chunks found/i)
    ).toBeVisible();
  });

  test("4. AI Chat SSE streaming, Use Architecture Graph toggle, and citation navigation to Explorer lines", async ({
    page,
  }) => {
    const state = createInitialState(true);
    await installApiRouter(page, state);

    await page.goto(`/chat?repoId=${REPO_ID}`);
    await expect(
      page.getByText("Ask RepoMind about your codebase")
    ).toBeVisible();

    // Open Retrieval panel and enable "Use Architecture Graph"
    await page.getByRole("button", { name: /Retrieval/i }).click();
    const graphToggle = page.getByLabel("Use Architecture Graph").first();
    await expect(graphToggle).toBeVisible();
    await graphToggle.check();
    await expect(graphToggle).toBeChecked();

    // Submit question and verify SSE streaming + citation badge
    const composer = page.getByPlaceholder(/Ask about auth-service-demo/i);
    await composer.fill("How does authentication work?");
    await composer.press("Enter");

    await expect(
      page.getByText(/User credentials are validated by/i).first()
    ).toBeVisible();

    // Verify backend request carried enable_graph_expansion: true
    const retrievalSettings = state.lastChatRunPayload
      ?.retrieval_settings as Record<string, unknown>;
    expect(retrievalSettings?.enable_graph_expansion).toBe(true);

    // Click citation badge [E1] -> Citation Viewer opens -> Full File -> Explorer highlights lines 8-11
    await page.getByRole("button", { name: /\[E1\]/i }).first().click();
    await expect(page.getByText("Lines 8–11")).toBeVisible();
    if (process.env.CAPTURE_SCREENSHOTS === "1") {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(250);
      await page.screenshot({ path: "../docs/screenshots/05-ai-chat-citations.png" });
    }
    await page.getByRole("link", { name: /Full File/i }).click();

    await page.waitForURL(
      `**/repos/${REPO_ID}/explorer?fileId=${FILE_AUTH_ID}&startLine=8&endLine=11`
    );
    await expect(page.getByText("authenticate_user").first()).toBeVisible();
    await expect(page.getByText(/L8–L11|Lines 8–11/i).first()).toBeVisible();
    if (process.env.CAPTURE_SCREENSHOTS === "1") {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(250);
      await page.screenshot({ path: "../docs/screenshots/03-explorer.png" });
    }
  });

  test("5. Architecture Graph Explorer: React Flow canvas, node/edge selection, neighborhood expansion, rebuild, empty & error states", async ({
    page,
  }) => {
    const state = createInitialState(true);
    await installApiRouter(page, state);

    await page.goto(`/repos/${REPO_ID}/architecture`);
    await expect(
      page.getByRole("heading", { name: "auth-service-demo" })
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Entity Inspector" })
    ).toBeVisible();

    // React Flow canvas renders nodes and edges
    const flowNodes = page.locator(".react-flow__node");
    await expect(flowNodes).toHaveCount(4);
    const flowEdges = page.locator(".react-flow__edge");
    await expect(flowEdges.first()).toBeVisible();

    // Select a node on the canvas -> inspector shows details
    await flowNodes.filter({ hasText: "authenticate_user" }).first().click();
    await expect(
      page.getByText("app/auth.py::authenticate_user").first()
    ).toBeVisible();
    if (process.env.CAPTURE_SCREENSHOTS === "1") {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(350);
      await page.screenshot({ path: "../docs/screenshots/06-architecture-graph.png" });
    }

    // Expand neighborhood from inspector
    await page
      .getByRole("button", { name: /Expand Neighborhood/i })
      .first()
      .click();
    await expect(
      page.getByText(/Focused neighborhood around authenticate_user/i)
    ).toBeVisible();
    expect(state.neighborsCalls).toBeGreaterThanOrEqual(1);

    // Select an edge (via edge label / edge interaction path) -> edge inspector appears
    await page.locator(".react-flow__edge").filter({ hasText: "CALLS" }).first().click({ force: true });
    await expect(page.getByText("static_verified").first()).toBeVisible();

    // Trigger Graph Rebuild
    await page.getByRole("button", { name: /Rebuild Graph/i }).click();
    await expect(
      page.getByText(/Architecture graph rebuild queued successfully/i)
    ).toBeVisible();
    expect(state.rebuildCalls).toBe(1);

    // Empty graph state
    state.emptyGraph = true;
    await page.reload();
    await expect(
      page.getByText(/Architecture graph not built yet|No architecture graph/i)
    ).toBeVisible();

    // Error state
    state.emptyGraph = false;
    state.failGraphOverview = true;
    await page.reload();
    await expect(
      page.getByText("Architecture graph store unavailable.")
    ).toBeVisible();
  });

  test("6. Stage 7 Change-Impact Analysis dashboard: submission, dependency graph, table, tests, and API endpoints", async ({
    page,
  }) => {
    const state = createInitialState(true);
    await installApiRouter(page, state);

    await page.goto(`/repos/${REPO_ID}/impact`);
    await expect(
      page.getByRole("heading", { name: "Configure Change-Impact Analysis" })
    ).toBeVisible();

    // Run manual change-impact analysis
    await page
      .getByRole("button", { name: /Run Change-Impact Analysis/i })
      .click();

    await expect(
      page.getByRole("heading", { name: "Deterministic Impact Summary" })
    ).toBeVisible();
    await expect(page.getByText("login_handler").first()).toBeVisible();

    // Dependency propagation React Flow canvas renders nodes and edges
    await expect(page.locator(".react-flow__node")).toHaveCount(2);
    await expect(page.locator(".react-flow__edge").first()).toBeVisible();

    // Evidence & Provenance, Regression Tests, and Affected API Endpoints render
    await expect(
      page.getByText("tests/test_auth.py::test_login_handler")
    ).toBeVisible();
    await expect(page.getByText("/login")).toBeVisible();
    if (process.env.CAPTURE_SCREENSHOTS === "1") {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(350);
      await page.screenshot({ path: "../docs/screenshots/07-change-impact.png" });
    }
  });

  test("7. Responsive viewports & accessibility: desktop, tablet, and mobile have zero horizontal overflow and working mobile nav", async ({
    page,
  }) => {
    const state = createInitialState(true);
    await installApiRouter(page, state);

    const viewports = [
      { name: "desktop", width: 1440, height: 900 },
      { name: "tablet", width: 768, height: 1024 },
      { name: "mobile", width: 390, height: 844 },
    ];

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });

      // Landing page
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const landingOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth
      );
      expect(landingOverflow, `Landing overflow at ${vp.name}`).toBeLessThanOrEqual(1);
      if (process.env.CAPTURE_SCREENSHOTS === "1" && vp.name === "desktop") {
        await page.waitForTimeout(250);
        await page.screenshot({ path: "../docs/screenshots/01-landing.png" });
      }

      // Authenticated Dashboard
      await page.goto("/dashboard");
      await expect(
        page.getByRole("heading", { name: "Repository Dashboard" })
      ).toBeVisible();
      const dashOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth
      );
      expect(dashOverflow, `Dashboard overflow at ${vp.name}`).toBeLessThanOrEqual(1);
      if (process.env.CAPTURE_SCREENSHOTS === "1" && vp.name === "desktop") {
        await page.waitForTimeout(250);
        await page.screenshot({ path: "../docs/screenshots/02-dashboard.png" });
      }

      // Skip-to-main-content link exists in DOM
      await expect(
        page.getByRole("link", { name: "Skip to main content" })
      ).toHaveAttribute("href", "#main-content");

      // On mobile & tablet viewports (< lg), sticky mobile/tablet navigation bar is visible
      const mobileNav = page.getByRole("navigation", {
        name: "Mobile workspace navigation",
      });
      if (vp.name === "desktop") {
        await expect(mobileNav).toBeHidden();
      } else {
        await expect(mobileNav).toBeVisible();
        if (process.env.CAPTURE_SCREENSHOTS === "1" && vp.name === "mobile") {
          await page.waitForTimeout(250);
          await page.screenshot({
            path: "../docs/screenshots/08-mobile-dashboard.png",
          });
        }
      }
    }
  });
});
