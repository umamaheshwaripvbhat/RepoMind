import type { ISODateString } from "@/types/auth";
import type { GraphExpansionStatus } from "@/types/graph";
import type { RetrievalMode } from "@/types/search";

export type LLMProviderName = "gemini" | "openai" | "ollama";
export type FallbackProviderSetting = LLMProviderName | "none";
export type ResponseStyle = "concise" | "detailed";

/**
 * User-facing conversation message roles.
 * Internal system prompts remain strictly backend-only and are never exposed here.
 */
export type ChatRole = "user" | "assistant";

export type ChatRunStatus =
  | "QUEUED"
  | "RUNNING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export const TERMINAL_CHAT_RUN_STATES: ReadonlySet<ChatRunStatus> = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export type FeedbackRating = "up" | "down";

/**
 * Evidence citation record.
 * - `citation_id` is the evidence identifier referenced in the answer (e.g. "E1", "E2").
 * - `id` is optional because streamed `citations` SSE events may arrive before
 *   database persistence completes.
 */
export interface ChatCitation {
  id?: string;
  citation_id: string;
  chunk_id: string;
  repository_id: string;
  file_id: string | null;
  file_path: string;
  symbol_name: string | null;
  language: string;
  start_line: number;
  end_line: number;
  snippet: string;
  commit_sha: string | null;
  chunk_index_version: string | null;
  rank: number;
  is_referenced_in_answer?: boolean;
  citation_location: string;
}

export interface ChatTokenUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  source: "provider_reported" | "unavailable";
}

export interface ChatRunMetrics {
  run_id: string;
  llm_provider: LLMProviderName;
  llm_model: string;
  retrieval_mode: RetrievalMode;
  retrieved_chunk_count: number;
  context_chunk_count: number;
  token_usage: ChatTokenUsage;
  retrieval_latency_ms: number;
  generation_latency_ms: number;
  total_duration_ms: number;
  estimated_cost_usd: number | null;
  provider_error_count: number;
  // Backward-compatible Stage 6 Graph-Enhanced RAG metrics
  original_retrieved_chunk_count?: number | null;
  graph_expanded_chunk_count?: number;
  graph_traversal_latency_ms?: number | null;
  graph_nodes_visited?: number;
  graph_edges_traversed?: number;
  graph_expansion_status?: GraphExpansionStatus;
  graph_version_used?: string | null;
  graph_warnings?: string[];
}

export interface ChatFeedback {
  id: string;
  message_id: string;
  conversation_id: string;
  user_id: string;
  rating: FeedbackRating;
  comment: string | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  run_id: string | null;
  role: ChatRole;
  content: string;
  is_partial: boolean;
  citations: ChatCitation[];
  metrics: ChatRunMetrics | null;
  feedback: ChatFeedback | null;
  created_at: ISODateString;
}

export interface ChatRetrievalSettings {
  mode?: RetrievalMode;
  top_k?: number;
  candidate_limit?: number;
  context_token_budget?: number;
  enable_reranker?: boolean;
  enable_graph_expansion?: boolean;
  branch?: string | null;
  languages?: string[];
  file_paths?: string[];
  path_prefix?: string | null;
  response_style?: ResponseStyle;
}

export interface ChatRequest {
  repository_id: string;
  conversation_id?: string | null;
  question: string;
  provider?: LLMProviderName | null;
  model?: string | null;
  retrieval_settings?: ChatRetrievalSettings;
}

export interface ChatRunResponse {
  id: string;
  conversation_id: string;
  repository_id: string;
  workspace_id: string;
  user_message_id: string | null;
  assistant_message_id: string | null;
  status: ChatRunStatus;
  trace_id: string;
  llm_provider: LLMProviderName;
  llm_model: string;
  fallback_used: boolean;
  fallback_from_provider: LLMProviderName | null;
  first_token_emitted: boolean;
  retrieval_config: Record<string, unknown>;
  commit_sha: string | null;
  chunk_index_version: string | null;
  vector_index_version: string | null;
  bm25_index_version: string | null;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  events_url: string;
  metrics: ChatRunMetrics | null;
  started_at: ISODateString | null;
  completed_at: ISODateString | null;
  cancelled_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

/**
 * Repository-scoped conversation summary.
 * - `user_id` identifies the conversation owner (creator).
 * - Conversations are private to their owner within `workspace_id`.
 * - Workspace `OWNER` and `ADMIN` members may inspect, rename, cancel, or delete
 *   workspace conversations for moderation/audit; other members (`MEMBER`/`VIEWER`)
 *   and non-members have no access.
 */
export interface ConversationSummary {
  id: string;
  workspace_id: string;
  repository_id: string;
  repository_name: string;
  user_id: string;
  title: string;
  message_count: number;
  last_message_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface ConversationDetail extends ConversationSummary {
  summary: string | null;
  messages: ChatMessage[];
  latest_run: ChatRunResponse | null;
}

export interface ChatProviderInfo {
  provider: LLMProviderName;
  display_name: string;
  configured: boolean;
  available: boolean;
  default_model: string | null;
  is_default: boolean;
  is_fallback: boolean;
  status_message: string;
}

export interface ChatConfiguration {
  workspace_id: string | null;
  default_provider: LLMProviderName;
  fallback_provider: FallbackProviderSetting;
  default_model: string | null;
  default_retrieval_mode: RetrievalMode;
  default_top_k: number;
  default_candidate_limit: number;
  default_context_token_budget: number;
  graph_expansion_available: boolean;
  can_edit_defaults: boolean;
  providers: ChatProviderInfo[];
}

export interface ChatConfigurationUpdate {
  workspace_id: string;
  default_provider?: LLMProviderName;
  fallback_provider?: FallbackProviderSetting;
  default_model?: string | null;
  default_retrieval_mode?: RetrievalMode;
  default_top_k?: number;
  default_candidate_limit?: number;
  default_context_token_budget?: number;
}

export type ChatEventType =
  | "status"
  | "citations"
  | "token"
  | "metrics"
  | "done"
  | "cancelled"
  | "error";

/**
 * Base envelope for every application-level SSE chat event.
 * - `event_id` matches the SSE `id:` frame and `Last-Event-ID` reconnection cursor.
 * - `sequence` is strictly monotonically increasing per chat run.
 * - Connection keep-alives use standard SSE comments (`: heartbeat`) rather than
 *   application events so `Last-Event-ID` is always preserved cleanly.
 */
export interface ChatEventBase {
  event_id: string;
  sequence: number;
  run_id: string;
  timestamp: ISODateString;
}

export interface ChatStatusEvent extends ChatEventBase {
  type: "status";
  status: ChatRunStatus;
  stage: string;
  message: string;
}

export interface ChatCitationsEvent extends ChatEventBase {
  type: "citations";
  retrieval_ms: number;
  citations: ChatCitation[];
}

export interface ChatTokenEvent extends ChatEventBase {
  type: "token";
  delta: string;
  provider: LLMProviderName;
  model: string;
}

export interface ChatMetricsEvent extends ChatEventBase {
  type: "metrics";
  metrics: ChatRunMetrics;
}

export interface ChatDoneEvent extends ChatEventBase {
  type: "done";
  status: "COMPLETED";
  assistant_message_id: string | null;
  content: string;
  citations: ChatCitation[];
  llm_provider: LLMProviderName;
  llm_model: string;
  fallback_used: boolean;
  rejected_invalid_citation_ids?: string[];
  metrics: ChatRunMetrics | null;
}

export interface ChatCancelledEvent extends ChatEventBase {
  type: "cancelled";
  status: "CANCELLED";
  partial_saved: boolean;
  assistant_message_id: string | null;
}

export interface ChatErrorEvent extends ChatEventBase {
  type: "error";
  status?: "FAILED";
  code: string;
  message: string;
  first_token_emitted: boolean;
  partial_saved: boolean;
  assistant_message_id?: string | null;
}

export type ChatEvent =
  | ChatStatusEvent
  | ChatCitationsEvent
  | ChatTokenEvent
  | ChatMetricsEvent
  | ChatDoneEvent
  | ChatCancelledEvent
  | ChatErrorEvent;
