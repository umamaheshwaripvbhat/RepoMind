import type {
  ApiErrorBody,
  AuditEventItem,
  AuthSessionResponse,
  MeResponse,
  MessageResponse,
  RefreshSessionItem,
  UserProfile,
  WorkspaceDetail,
  WorkspaceMemberItem,
  WorkspaceRole,
  WorkspaceSummary,
} from "@/types/auth";
import type {
  ChatConfiguration,
  ChatConfigurationUpdate,
  ChatEvent,
  ChatFeedback,
  ChatProviderInfo,
  ChatRequest,
  ChatRunResponse,
  ConversationDetail,
  ConversationSummary,
  FeedbackRating,
} from "@/types/chat";
import type {
  GraphBuildJob,
  GraphEdgeListResponse,
  GraphExpansionRequest,
  GraphExpansionResponse,
  GraphNeighborResponse,
  GraphNodeDetailResponse,
  GraphNodeListResponse,
  GraphNodeType,
  GraphOverviewResponse,
  GraphRebuildResponse,
  GraphRelationshipType,
  GraphStatistics,
  GraphTraversalDirection,
} from "@/types/graph";
import type {
  ImpactAnalysisApisResponse,
  ImpactAnalysisDetailResponse,
  ImpactAnalysisItemsResponse,
  ImpactAnalysisListResponse,
  ImpactAnalysisProgressEvent,
  ImpactAnalysisRequest,
  ImpactAnalysisResponse,
  ImpactAnalysisStatus,
  ImpactAnalysisTestsResponse,
  ImpactLevel,
  ImpactType,
} from "@/types/impact";
import type { IndexingStatusResponse } from "@/types/indexing";
import type { RetrievalRequest, RetrievalResponse } from "@/types/search";
import type {
  CodeChunkItem,
  CodeSymbolDetailResponse,
  CodeSymbolItem,
  FileContentResponse,
  FileImportItem,
  ParsingStatusResponse,
} from "@/types/parsing";
import type {
  IndexingJobResponse,
  JobProgressEvent,
  RepositoryCreateResponse,
  RepositoryDetailResponse,
  RepositoryFileItem,
  RepositorySummary,
  SecretFindingItem,
} from "@/types/repository";
import type {
  ConnectivitySnapshot,
  HealthResponse,
  ReadinessResponse,
} from "@/types/system";

const CSRF_COOKIE_NAME = "repomind_csrf_token";
const CSRF_HEADER_NAME = "X-CSRF-Token";
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

let cachedCsrfToken: string | null = null;
let refreshInFlight: Promise<boolean> | null = null;

/** Reset module-level CSRF/refresh state for isolated automated tests. */
export function resetApiClientStateForTests(): void {
  cachedCsrfToken = null;
  refreshInFlight = null;
}

export class ApiClientError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {}
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

/**
 * Centralized API base URL helper.
 * All requests send `credentials: "include"` so HttpOnly session cookies work
 * without ever storing authentication tokens in localStorage or sessionStorage.
 */
export function getApiBaseUrl(): string {
  return (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(
    /\/+$/,
    ""
  );
}

export function readCsrfTokenFromCookie(): string | null {
  if (typeof document === "undefined") {
    return cachedCsrfToken;
  }
  const cookies = document.cookie ? document.cookie.split(";") : [];
  for (const rawCookie of cookies) {
    const trimmed = rawCookie.trim();
    if (trimmed.startsWith(`${CSRF_COOKIE_NAME}=`)) {
      return decodeURIComponent(trimmed.slice(CSRF_COOKIE_NAME.length + 1));
    }
  }
  return cachedCsrfToken;
}

export async function ensureCsrfToken(forceRefresh = false): Promise<string> {
  if (!forceRefresh) {
    const existing = readCsrfTokenFromCookie();
    if (existing) {
      cachedCsrfToken = existing;
      return existing;
    }
  }

  const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/csrf`, {
    method: "GET",
    credentials: "include",
    cache: "no-store",
  });
  if (!res.ok) {
    throw new ApiClientError(
      res.status,
      "CSRF_INIT_FAILED",
      "Unable to initialize CSRF protection token."
    );
  }
  const data = (await res.json()) as { csrf_token: string };
  cachedCsrfToken = data.csrf_token;
  return data.csrf_token;
}

async function parseErrorResponse(res: Response): Promise<ApiClientError> {
  try {
    const body = (await res.json()) as Partial<ApiErrorBody>;
    if (body.error) {
      return new ApiClientError(
        res.status,
        body.error.code || "API_ERROR",
        body.error.message || `Request failed with HTTP ${res.status}.`,
        body.error.details || {}
      );
    }
  } catch {
    // Non-JSON response fallback
  }
  return new ApiClientError(
    res.status,
    "HTTP_ERROR",
    `Request failed with HTTP ${res.status}.`
  );
}

async function attemptSilentRefresh(): Promise<boolean> {
  if (refreshInFlight) {
    return refreshInFlight;
  }

  refreshInFlight = (async () => {
    try {
      const csrf = await ensureCsrfToken();
      const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: {
          [CSRF_HEADER_NAME]: csrf,
        },
      });
      if (!res.ok) {
        return false;
      }
      const data = (await res.json()) as AuthSessionResponse;
      if (data.csrf_token) {
        cachedCsrfToken = data.csrf_token;
      }
      return true;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();

  return refreshInFlight;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  retryOnAuthExpired?: boolean;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {}
): Promise<T> {
  const method = options.method ?? "GET";
  const retryOnAuthExpired = options.retryOnAuthExpired ?? true;

  const headers: Record<string, string> = {};
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  if (MUTATING_METHODS.has(method)) {
    const csrf = await ensureCsrfToken();
    headers[CSRF_HEADER_NAME] = csrf;
  }

  const res = await fetch(`${getApiBaseUrl()}${path}`, {
    method,
    credentials: "include",
    cache: "no-store",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  // If access token expired, transparently rotate refresh session once and retry
  if (
    res.status === 401 &&
    retryOnAuthExpired &&
    !path.startsWith("/api/v1/auth/login") &&
    !path.startsWith("/api/v1/auth/register") &&
    !path.startsWith("/api/v1/auth/refresh")
  ) {
    const refreshed = await attemptSilentRefresh();
    if (refreshed) {
      return apiRequest<T>(path, { ...options, retryOnAuthExpired: false });
    }
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("repomind:session-expired"));
    }
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }

  const data = (await res.json()) as T;
  if (
    data &&
    typeof data === "object" &&
    "csrf_token" in data &&
    typeof (data as { csrf_token?: unknown }).csrf_token === "string"
  ) {
    cachedCsrfToken = (data as { csrf_token: string }).csrf_token;
  }
  return data;
}

// --- Stage 0 Connectivity Checks ---

export async function checkBackendConnectivity(): Promise<ConnectivitySnapshot> {
  const apiBaseUrl = getApiBaseUrl();
  const startedAt = performance.now();

  try {
    const [healthRes, readyRes] = await Promise.all([
      fetch(`${apiBaseUrl}/api/v1/health`, {
        method: "GET",
        credentials: "include",
        cache: "no-store",
      }),
      fetch(`${apiBaseUrl}/api/v1/ready`, {
        method: "GET",
        credentials: "include",
        cache: "no-store",
      }),
    ]);

    const roundtripMs = Math.round(performance.now() - startedAt);
    const health = healthRes.ok
      ? ((await healthRes.json()) as HealthResponse)
      : null;

    let readiness: ReadinessResponse | null = null;
    try {
      readiness = (await readyRes.json()) as ReadinessResponse;
    } catch {
      readiness = null;
    }

    return {
      apiBaseUrl,
      checkedAt: new Date().toISOString(),
      roundtripMs,
      health,
      readiness,
      httpStatus: readyRes.status,
      error: healthRes.ok
        ? null
        : `Health endpoint returned HTTP ${healthRes.status}.`,
    };
  } catch (err) {
    const roundtripMs = Math.round(performance.now() - startedAt);
    const message =
      err instanceof Error
        ? err.message
        : "Unable to reach the FastAPI backend.";

    return {
      apiBaseUrl,
      checkedAt: new Date().toISOString(),
      roundtripMs,
      health: null,
      readiness: null,
      httpStatus: null,
      error: `Backend unreachable at ${apiBaseUrl} (${message}).`,
    };
  }
}

// --- Stage 1 Authentication & Security API ---

export async function registerUser(payload: {
  full_name: string;
  email: string;
  password: string;
  confirm_password: string;
  terms_accepted: boolean;
}): Promise<AuthSessionResponse> {
  return apiRequest<AuthSessionResponse>("/api/v1/auth/register", {
    method: "POST",
    body: payload,
    retryOnAuthExpired: false,
  });
}

export async function loginUser(payload: {
  email: string;
  password: string;
  remember_me: boolean;
}): Promise<AuthSessionResponse> {
  return apiRequest<AuthSessionResponse>("/api/v1/auth/login", {
    method: "POST",
    body: payload,
    retryOnAuthExpired: false,
  });
}

export async function logoutCurrentSession(): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/v1/auth/logout", {
    method: "POST",
    retryOnAuthExpired: false,
  });
}

export async function logoutAllSessions(): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/v1/auth/logout-all", {
    method: "POST",
  });
}

export async function fetchMe(): Promise<MeResponse> {
  return apiRequest<MeResponse>("/api/v1/auth/me", { method: "GET" });
}

export async function updateProfile(payload: {
  full_name?: string;
  github_pat?: string;
}): Promise<UserProfile> {
  return apiRequest<UserProfile>("/api/v1/auth/me", {
    method: "PATCH",
    body: payload,
  });
}

export async function changePassword(payload: {
  current_password: string;
  new_password: string;
  confirm_new_password: string;
}): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/v1/auth/change-password", {
    method: "POST",
    body: payload,
  });
}

export async function requestPasswordReset(
  email: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/v1/auth/forgot-password", {
    method: "POST",
    body: { email },
    retryOnAuthExpired: false,
  });
}

export async function fetchSessions(): Promise<RefreshSessionItem[]> {
  return apiRequest<RefreshSessionItem[]>("/api/v1/auth/sessions", {
    method: "GET",
  });
}

export async function fetchAuditEvents(): Promise<AuditEventItem[]> {
  return apiRequest<AuditEventItem[]>("/api/v1/auth/audit-events", {
    method: "GET",
  });
}

// --- Stage 1 Workspace & RBAC API ---

export async function listWorkspaces(): Promise<WorkspaceSummary[]> {
  return apiRequest<WorkspaceSummary[]>("/api/v1/workspaces", {
    method: "GET",
  });
}

export async function createWorkspace(name: string): Promise<WorkspaceSummary> {
  return apiRequest<WorkspaceSummary>("/api/v1/workspaces", {
    method: "POST",
    body: { name },
  });
}

export async function fetchWorkspaceDetail(
  workspaceId: string
): Promise<WorkspaceDetail> {
  return apiRequest<WorkspaceDetail>(`/api/v1/workspaces/${workspaceId}`, {
    method: "GET",
  });
}

export async function renameWorkspace(
  workspaceId: string,
  name: string
): Promise<WorkspaceSummary> {
  return apiRequest<WorkspaceSummary>(`/api/v1/workspaces/${workspaceId}`, {
    method: "PATCH",
    body: { name },
  });
}

export async function deleteWorkspace(
  workspaceId: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(`/api/v1/workspaces/${workspaceId}`, {
    method: "DELETE",
  });
}

export async function inviteWorkspaceMember(
  workspaceId: string,
  payload: { email: string; role: WorkspaceRole }
): Promise<WorkspaceMemberItem> {
  return apiRequest<WorkspaceMemberItem>(
    `/api/v1/workspaces/${workspaceId}/members`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function updateWorkspaceMemberRole(
  workspaceId: string,
  memberUserId: string,
  role: WorkspaceRole
): Promise<WorkspaceMemberItem> {
  return apiRequest<WorkspaceMemberItem>(
    `/api/v1/workspaces/${workspaceId}/members/${memberUserId}`,
    {
      method: "PATCH",
      body: { role },
    }
  );
}

export async function removeWorkspaceMember(
  workspaceId: string,
  memberUserId: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(
    `/api/v1/workspaces/${workspaceId}/members/${memberUserId}`,
    {
      method: "DELETE",
    }
  );
}

// --- Stage 2 Repository Management, Ingestion, Secret Scanning & Jobs API ---

export async function listRepositories(
  workspaceId: string,
  options?: { status?: string; q?: string }
): Promise<RepositorySummary[]> {
  const params = new URLSearchParams({ workspace_id: workspaceId });
  if (options?.status) params.set("status", options.status);
  if (options?.q) params.set("q", options.q);
  return apiRequest<RepositorySummary[]>(`/api/v1/repos?${params.toString()}`, {
    method: "GET",
  });
}

export async function connectGitHubRepository(payload: {
  workspace_id: string;
  url: string;
  branch?: string;
  name?: string;
}): Promise<RepositoryCreateResponse> {
  return apiRequest<RepositoryCreateResponse>("/api/v1/repos/github", {
    method: "POST",
    body: payload,
  });
}

export async function uploadZipRepository(payload: {
  workspace_id: string;
  file: File;
  name?: string;
}): Promise<RepositoryCreateResponse> {
  const submit = async (retried = false): Promise<RepositoryCreateResponse> => {
    const csrf = await ensureCsrfToken();
    const formData = new FormData();
    formData.append("workspace_id", payload.workspace_id);
    if (payload.name && payload.name.trim()) {
      formData.append("name", payload.name.trim());
    }
    formData.append("file", payload.file);

    const res = await fetch(`${getApiBaseUrl()}/api/v1/repos/upload`, {
      method: "POST",
      credentials: "include",
      headers: {
        [CSRF_HEADER_NAME]: csrf,
      },
      body: formData,
    });

    if (res.status === 401 && !retried) {
      const refreshed = await attemptSilentRefresh();
      if (refreshed) {
        return submit(true);
      }
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("repomind:session-expired"));
      }
    }

    if (!res.ok) {
      throw await parseErrorResponse(res);
    }
    return (await res.json()) as RepositoryCreateResponse;
  };

  return submit(false);
}

export async function fetchRepositoryDetail(
  repoId: string
): Promise<RepositoryDetailResponse> {
  return apiRequest<RepositoryDetailResponse>(`/api/v1/repos/${repoId}`, {
    method: "GET",
  });
}

export async function renameRepository(
  repoId: string,
  name: string
): Promise<RepositorySummary> {
  return apiRequest<RepositorySummary>(`/api/v1/repos/${repoId}`, {
    method: "PATCH",
    body: { name },
  });
}

export async function deleteRepository(
  repoId: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(`/api/v1/repos/${repoId}`, {
    method: "DELETE",
  });
}

export async function fetchRepositoryFiles(
  repoId: string,
  options?: { language?: string; prefix?: string }
): Promise<RepositoryFileItem[]> {
  const params = new URLSearchParams();
  if (options?.language) params.set("language", options.language);
  if (options?.prefix) params.set("prefix", options.prefix);
  const query = params.toString();
  return apiRequest<RepositoryFileItem[]>(
    `/api/v1/repos/${repoId}/files${query ? `?${query}` : ""}`,
    { method: "GET" }
  );
}

export async function fetchRepositoryFindings(
  repoId: string
): Promise<SecretFindingItem[]> {
  return apiRequest<SecretFindingItem[]>(`/api/v1/repos/${repoId}/findings`, {
    method: "GET",
  });
}

export async function reviewSecretFinding(
  repoId: string,
  findingId: string,
  payload: { is_false_positive: boolean; false_positive_reason?: string }
): Promise<SecretFindingItem> {
  return apiRequest<SecretFindingItem>(
    `/api/v1/repos/${repoId}/findings/${findingId}`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export async function cancelIngestionJob(
  jobId: string
): Promise<IndexingJobResponse> {
  return apiRequest<IndexingJobResponse>(`/api/v1/jobs/${jobId}/cancel`, {
    method: "POST",
  });
}

export async function retryIngestionJob(
  jobId: string
): Promise<IndexingJobResponse> {
  return apiRequest<IndexingJobResponse>(`/api/v1/jobs/${jobId}/retry`, {
    method: "POST",
  });
}

export function subscribeToJobEvents(
  jobId: string,
  handlers: {
    onEvent: (event: JobProgressEvent) => void;
    onDone?: (state: string) => void;
    onError?: () => void;
  }
): () => void {
  if (typeof window === "undefined" || typeof EventSource === "undefined") {
    return () => {};
  }

  const seenEventIds = new Set<string>();
  let highestSequence = -1;

  const source = new EventSource(
    `${getApiBaseUrl()}/api/v1/jobs/${jobId}/events`,
    { withCredentials: true }
  );

  const handlePayload = (rawEvent: Event) => {
    const messageEvent = rawEvent as MessageEvent<string>;
    try {
      const parsed = JSON.parse(messageEvent.data) as JobProgressEvent;
      if (parsed.event_id && seenEventIds.has(parsed.event_id)) {
        return;
      }
      if (
        typeof parsed.sequence === "number" &&
        parsed.sequence < highestSequence
      ) {
        return;
      }
      if (parsed.event_id) {
        seenEventIds.add(parsed.event_id);
      }
      if (typeof parsed.sequence === "number") {
        highestSequence = parsed.sequence;
      }
      handlers.onEvent(parsed);
    } catch {
      // Ignore malformed keepalive frames
    }
  };

  source.addEventListener("status", handlePayload);
  source.addEventListener("progress", handlePayload);
  source.addEventListener("done", (rawEvent) => {
    const messageEvent = rawEvent as MessageEvent<string>;
    try {
      const parsed = JSON.parse(messageEvent.data) as { state: string };
      handlers.onDone?.(parsed.state);
    } catch {
      handlers.onDone?.("DONE");
    }
    source.close();
  });

  source.onerror = () => {
    handlers.onError?.();
  };

  return () => {
    source.close();
  };
}

// --- Stage 3 Tree-sitter Parsing, File Content, Symbols, Chunks & Imports API ---

export async function startRepositoryParsing(
  repoId: string
): Promise<IndexingJobResponse> {
  return apiRequest<IndexingJobResponse>(`/api/v1/repos/${repoId}/parse`, {
    method: "POST",
  });
}

export async function fetchParsingStatus(
  repoId: string
): Promise<ParsingStatusResponse> {
  return apiRequest<ParsingStatusResponse>(
    `/api/v1/repos/${repoId}/parsing-status`,
    { method: "GET" }
  );
}

export async function fetchFileContent(
  repoId: string,
  fileId: string
): Promise<FileContentResponse> {
  return apiRequest<FileContentResponse>(
    `/api/v1/repos/${repoId}/files/${fileId}/content`,
    { method: "GET" }
  );
}

export async function fetchFileSymbols(
  repoId: string,
  fileId: string
): Promise<CodeSymbolItem[]> {
  return apiRequest<CodeSymbolItem[]>(
    `/api/v1/repos/${repoId}/files/${fileId}/symbols`,
    { method: "GET" }
  );
}

export async function fetchFileChunks(
  repoId: string,
  fileId: string
): Promise<CodeChunkItem[]> {
  return apiRequest<CodeChunkItem[]>(
    `/api/v1/repos/${repoId}/files/${fileId}/chunks`,
    { method: "GET" }
  );
}

export async function fetchFileImports(
  repoId: string,
  fileId: string
): Promise<FileImportItem[]> {
  return apiRequest<FileImportItem[]>(
    `/api/v1/repos/${repoId}/files/${fileId}/imports`,
    { method: "GET" }
  );
}

export async function searchRepositorySymbols(
  repoId: string,
  options?: { q?: string; symbol_type?: string; language?: string }
): Promise<CodeSymbolItem[]> {
  const params = new URLSearchParams();
  if (options?.q) params.set("q", options.q);
  if (options?.symbol_type) params.set("symbol_type", options.symbol_type);
  if (options?.language) params.set("language", options.language);
  const query = params.toString();
  return apiRequest<CodeSymbolItem[]>(
    `/api/v1/repos/${repoId}/symbols${query ? `?${query}` : ""}`,
    { method: "GET" }
  );
}

export async function fetchSymbolDetail(
  repoId: string,
  symbolId: string
): Promise<CodeSymbolDetailResponse> {
  return apiRequest<CodeSymbolDetailResponse>(
    `/api/v1/repos/${repoId}/symbols/${symbolId}`,
    { method: "GET" }
  );
}

// --- Stage 4 Embeddings, Versioned BM25S & Hybrid Search Playground API ---

export async function startRepositoryIndexing(
  repoId: string,
  payload?: { batch_size?: number; force_rebuild?: boolean }
): Promise<IndexingJobResponse> {
  return apiRequest<IndexingJobResponse>(`/api/v1/repos/${repoId}/index`, {
    method: "POST",
    body: payload ?? {},
  });
}

export async function fetchIndexingStatus(
  repoId: string
): Promise<IndexingStatusResponse> {
  return apiRequest<IndexingStatusResponse>(
    `/api/v1/repos/${repoId}/indexing-status`,
    { method: "GET" }
  );
}

export async function searchRepositoryCode(
  repoId: string,
  payload: RetrievalRequest
): Promise<RetrievalResponse> {
  return apiRequest<RetrievalResponse>(`/api/v1/repos/${repoId}/search`, {
    method: "POST",
    body: payload,
  });
}

// --- Stage 5 AI Chat, Conversations, Citations, Feedback & Provider Settings API ---

export async function createConversation(payload: {
  repository_id: string;
  title?: string;
}): Promise<ConversationSummary> {
  return apiRequest<ConversationSummary>("/api/v1/conversations", {
    method: "POST",
    body: payload,
  });
}

export async function listConversations(
  workspaceId: string,
  options?: { repository_id?: string; q?: string }
): Promise<ConversationSummary[]> {
  const params = new URLSearchParams({ workspace_id: workspaceId });
  if (options?.repository_id) params.set("repository_id", options.repository_id);
  if (options?.q) params.set("q", options.q);
  return apiRequest<ConversationSummary[]>(
    `/api/v1/conversations?${params.toString()}`,
    { method: "GET" }
  );
}

export async function fetchConversationDetail(
  conversationId: string
): Promise<ConversationDetail> {
  return apiRequest<ConversationDetail>(
    `/api/v1/conversations/${conversationId}`,
    { method: "GET" }
  );
}

export async function renameConversation(
  conversationId: string,
  title: string
): Promise<ConversationSummary> {
  return apiRequest<ConversationSummary>(
    `/api/v1/conversations/${conversationId}`,
    {
      method: "PATCH",
      body: { title },
    }
  );
}

export async function deleteConversation(
  conversationId: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(
    `/api/v1/conversations/${conversationId}`,
    { method: "DELETE" }
  );
}

export async function createChatRun(
  payload: ChatRequest
): Promise<ChatRunResponse> {
  return apiRequest<ChatRunResponse>("/api/v1/chat/runs", {
    method: "POST",
    body: payload,
  });
}

export async function fetchChatRun(runId: string): Promise<ChatRunResponse> {
  return apiRequest<ChatRunResponse>(`/api/v1/chat/runs/${runId}`, {
    method: "GET",
  });
}

export async function cancelChatRun(runId: string): Promise<ChatRunResponse> {
  return apiRequest<ChatRunResponse>(`/api/v1/chat/runs/${runId}/cancel`, {
    method: "POST",
  });
}

export async function retryChatRun(runId: string): Promise<ChatRunResponse> {
  return apiRequest<ChatRunResponse>(`/api/v1/chat/runs/${runId}/retry`, {
    method: "POST",
  });
}

export async function submitMessageFeedback(
  messageId: string,
  payload: { rating: FeedbackRating; comment?: string }
): Promise<ChatFeedback> {
  return apiRequest<ChatFeedback>(
    `/api/v1/chat/messages/${messageId}/feedback`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function fetchChatConfiguration(
  workspaceId?: string
): Promise<ChatConfiguration> {
  const query = workspaceId
    ? `?workspace_id=${encodeURIComponent(workspaceId)}`
    : "";
  return apiRequest<ChatConfiguration>(`/api/v1/chat/configuration${query}`, {
    method: "GET",
  });
}

export async function updateChatConfiguration(
  payload: ChatConfigurationUpdate
): Promise<ChatConfiguration> {
  return apiRequest<ChatConfiguration>("/api/v1/chat/configuration", {
    method: "PATCH",
    body: payload,
  });
}

export async function fetchChatProviders(
  workspaceId?: string
): Promise<ChatProviderInfo[]> {
  const query = workspaceId
    ? `?workspace_id=${encodeURIComponent(workspaceId)}`
    : "";
  return apiRequest<ChatProviderInfo[]>(`/api/v1/chat/providers${query}`, {
    method: "GET",
  });
}

export function subscribeToChatRunEvents(
  runId: string,
  callbacks: {
    onEvent: (event: ChatEvent) => void;
    onTerminal?: (event: ChatEvent) => void;
    onConnectionError?: () => void;
  }
): () => void {
  let closed = false;
  let lastStreamId: string | null = null;
  let lastSequence = 0;
  const seenEventIds = new Set<string>();
  let source: EventSource | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const connect = () => {
    if (closed) return;
    const base = getApiBaseUrl();
    const suffix = lastStreamId
      ? `?last_event_id=${encodeURIComponent(lastStreamId)}`
      : "";
    source = new EventSource(
      `${base}/api/v1/chat/runs/${runId}/events${suffix}`,
      { withCredentials: true }
    );

    const handleRaw = (ev: MessageEvent) => {
      if (closed) return;
      try {
        const parsed = JSON.parse(ev.data) as ChatEvent;
        const eventCursor = ev.lastEventId || parsed.event_id;
        if (eventCursor) {
          lastStreamId = eventCursor;
        }
        if (parsed.event_id && seenEventIds.has(parsed.event_id)) {
          return;
        }
        if (parsed.sequence > 0 && parsed.sequence <= lastSequence) {
          return;
        }
        if (parsed.event_id) seenEventIds.add(parsed.event_id);
        if (parsed.sequence > 0) lastSequence = parsed.sequence;
        callbacks.onEvent(parsed);
        if (
          parsed.type === "done" ||
          parsed.type === "cancelled" ||
          parsed.type === "error"
        ) {
          closed = true;
          source?.close();
          callbacks.onTerminal?.(parsed);
        }
      } catch {
        // Ignore malformed SSE payload
      }
    };

    for (const evtType of [
      "status",
      "citations",
      "token",
      "metrics",
      "done",
      "cancelled",
      "error",
    ]) {
      source.addEventListener(evtType, handleRaw as EventListener);
    }

    source.onerror = () => {
      if (closed) return;
      source?.close();
      callbacks.onConnectionError?.();
      reconnectTimer = setTimeout(connect, 1500);
    };
  };

  connect();

  return () => {
    closed = true;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    source?.close();
  };
}

// --- Stage 6: Architecture Graph & Graph-Enhanced RAG ---

export async function fetchRepositoryGraph(
  repositoryId: string
): Promise<GraphOverviewResponse> {
  return apiRequest<GraphOverviewResponse>(
    `/api/v1/repos/${repositoryId}/graph`,
    { method: "GET" }
  );
}

export async function fetchGraphNodes(
  repositoryId: string,
  params?: {
    q?: string;
    node_types?: GraphNodeType[];
    languages?: string[];
    file_path?: string;
    limit?: number;
    offset?: number;
  }
): Promise<GraphNodeListResponse> {
  const qs = new URLSearchParams();
  if (params?.q) qs.set("q", params.q);
  if (params?.file_path) qs.set("file_path", params.file_path);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  for (const nt of params?.node_types ?? []) qs.append("node_type", nt);
  for (const lang of params?.languages ?? []) qs.append("language", lang);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<GraphNodeListResponse>(
    `/api/v1/repos/${repositoryId}/graph/nodes${query}`,
    { method: "GET" }
  );
}

export async function fetchGraphNodeDetail(
  repositoryId: string,
  nodeId: string
): Promise<GraphNodeDetailResponse> {
  return apiRequest<GraphNodeDetailResponse>(
    `/api/v1/repos/${repositoryId}/graph/nodes/${encodeURIComponent(nodeId)}`,
    { method: "GET" }
  );
}

export async function fetchGraphNodeNeighbors(
  repositoryId: string,
  nodeId: string,
  params?: {
    direction?: GraphTraversalDirection;
    relation_types?: GraphRelationshipType[];
    node_types?: GraphNodeType[];
    max_depth?: number;
    max_nodes?: number;
    min_confidence?: number;
  }
): Promise<GraphNeighborResponse> {
  const qs = new URLSearchParams();
  if (params?.direction) qs.set("direction", params.direction);
  if (params?.max_depth !== undefined)
    qs.set("max_depth", String(params.max_depth));
  if (params?.max_nodes !== undefined)
    qs.set("max_nodes", String(params.max_nodes));
  if (params?.min_confidence !== undefined)
    qs.set("min_confidence", String(params.min_confidence));
  for (const rt of params?.relation_types ?? []) qs.append("relation_type", rt);
  for (const nt of params?.node_types ?? []) qs.append("node_type", nt);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<GraphNeighborResponse>(
    `/api/v1/repos/${repositoryId}/graph/nodes/${encodeURIComponent(nodeId)}/neighbors${query}`,
    { method: "GET" }
  );
}

export async function fetchGraphEdges(
  repositoryId: string,
  params?: {
    source_node_id?: string;
    target_node_id?: string;
    relation_types?: GraphRelationshipType[];
    min_confidence?: number;
    limit?: number;
    offset?: number;
  }
): Promise<GraphEdgeListResponse> {
  const qs = new URLSearchParams();
  if (params?.source_node_id) qs.set("source_node_id", params.source_node_id);
  if (params?.target_node_id) qs.set("target_node_id", params.target_node_id);
  if (params?.min_confidence !== undefined)
    qs.set("min_confidence", String(params.min_confidence));
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  for (const rt of params?.relation_types ?? []) qs.append("relation_type", rt);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<GraphEdgeListResponse>(
    `/api/v1/repos/${repositoryId}/graph/edges${query}`,
    { method: "GET" }
  );
}

export async function fetchGraphStatistics(
  repositoryId: string
): Promise<GraphStatistics> {
  return apiRequest<GraphStatistics>(
    `/api/v1/repos/${repositoryId}/graph/statistics`,
    { method: "GET" }
  );
}

export async function triggerGraphRebuild(
  repositoryId: string,
  forceRebuild = false
): Promise<GraphRebuildResponse> {
  return apiRequest<GraphRebuildResponse>(
    `/api/v1/repos/${repositoryId}/graph/rebuild`,
    {
      method: "POST",
      body: { force_rebuild: forceRebuild },
    }
  );
}

export async function cancelGraphBuildJob(
  repositoryId: string,
  jobId: string
): Promise<GraphBuildJob> {
  return apiRequest<GraphBuildJob>(
    `/api/v1/repos/${repositoryId}/graph/jobs/${jobId}/cancel`,
    { method: "POST" }
  );
}

export async function expandRepositoryGraph(
  repositoryId: string,
  payload: GraphExpansionRequest
): Promise<GraphExpansionResponse> {
  return apiRequest<GraphExpansionResponse>(
    `/api/v1/repos/${repositoryId}/graph/expand`,
    {
      method: "POST",
      body: payload,
    }
  );
}

// --- Stage 7 Advanced Change-Impact Analysis API ---

export async function createImpactAnalysis(
  repositoryId: string,
  payload: ImpactAnalysisRequest
): Promise<ImpactAnalysisResponse> {
  return apiRequest<ImpactAnalysisResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function listImpactAnalyses(
  repositoryId: string,
  params?: {
    status?: ImpactAnalysisStatus;
    revision?: string;
    limit?: number;
    offset?: number;
  }
): Promise<ImpactAnalysisListResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.revision) qs.set("revision", params.revision);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<ImpactAnalysisListResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses${query}`,
    { method: "GET" }
  );
}

export async function fetchImpactAnalysisDetail(
  repositoryId: string,
  analysisId: string
): Promise<ImpactAnalysisDetailResponse> {
  return apiRequest<ImpactAnalysisDetailResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}`,
    { method: "GET" }
  );
}

export async function fetchImpactAnalysisItems(
  repositoryId: string,
  analysisId: string,
  params?: {
    impact_level?: ImpactLevel;
    impact_type?: ImpactType;
    node_type?: string;
    file_path?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }
): Promise<ImpactAnalysisItemsResponse> {
  const qs = new URLSearchParams();
  if (params?.impact_level) qs.set("impact_level", params.impact_level);
  if (params?.impact_type) qs.set("impact_type", params.impact_type);
  if (params?.node_type) qs.set("node_type", params.node_type);
  if (params?.file_path) qs.set("file_path", params.file_path);
  if (params?.q) qs.set("q", params.q);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return apiRequest<ImpactAnalysisItemsResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/items${query}`,
    { method: "GET" }
  );
}

export async function fetchImpactAnalysisTests(
  repositoryId: string,
  analysisId: string
): Promise<ImpactAnalysisTestsResponse> {
  return apiRequest<ImpactAnalysisTestsResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/tests`,
    { method: "GET" }
  );
}

export async function fetchImpactAnalysisApis(
  repositoryId: string,
  analysisId: string
): Promise<ImpactAnalysisApisResponse> {
  return apiRequest<ImpactAnalysisApisResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/apis`,
    { method: "GET" }
  );
}

export async function cancelImpactAnalysis(
  repositoryId: string,
  analysisId: string
): Promise<ImpactAnalysisResponse> {
  return apiRequest<ImpactAnalysisResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/cancel`,
    { method: "POST" }
  );
}

export async function deleteImpactAnalysis(
  repositoryId: string,
  analysisId: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(
    `/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}`,
    { method: "DELETE" }
  );
}

export function subscribeToImpactEvents(
  repositoryId: string,
  analysisId: string,
  handlers: {
    onProgress: (event: ImpactAnalysisProgressEvent) => void;
    onDone?: (event: ImpactAnalysisProgressEvent) => void;
    onError?: () => void;
  }
): () => void {
  if (typeof window === "undefined" || typeof EventSource === "undefined") {
    return () => {};
  }
  const source = new EventSource(
    `${getApiBaseUrl()}/api/v1/repos/${repositoryId}/impact-analyses/${analysisId}/events`,
    { withCredentials: true }
  );

  const parse = (ev: MessageEvent): ImpactAnalysisProgressEvent | null => {
    try {
      return JSON.parse(ev.data) as ImpactAnalysisProgressEvent;
    } catch {
      return null;
    }
  };

  source.addEventListener("progress", (ev) => {
    const parsed = parse(ev as MessageEvent);
    if (parsed) handlers.onProgress(parsed);
  });

  source.addEventListener("done", (ev) => {
    const parsed = parse(ev as MessageEvent);
    if (parsed) {
      handlers.onProgress(parsed);
      handlers.onDone?.(parsed);
    }
    source.close();
  });

  source.onerror = () => {
    handlers.onError?.();
    source.close();
  };

  return () => {
    source.close();
  };
}
