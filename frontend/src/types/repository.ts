import type { ISODateString } from "@/types/auth";

export type RepositorySourceType = "github" | "zip";

export type RepositoryStatus =
  | "queued"
  | "ingesting"
  | "ready_for_parsing"
  | "parsing"
  | "ready_for_embedding"
  | "indexing"
  | "ready"
  | "failed"
  | "cancelled";

export type JobState =
  | "QUEUED"
  | "FETCHING"
  | "EXTRACTING"
  | "SCANNING"
  | "PARSING"
  | "CHUNKING"
  | "EMBEDDING"
  | "BM25_INDEXING"
  | "FAILED"
  | "CANCELLED"
  | "COMPLETED";

export type ParserType = "tree_sitter" | "fallback" | "none";

export type ParseStatus =
  | "pending"
  | "parsed"
  | "partial"
  | "failed"
  | "skipped";

export type SecretSeverity =
  | "critical"
  | "high"
  | "medium"
  | "low"
  | "info";

export type SecretAction =
  | "excluded"
  | "redacted"
  | "ignored"
  | "review_required";

export const TERMINAL_JOB_STATES: ReadonlySet<JobState> = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export interface IndexingJobResponse {
  id: string;
  repository_id: string;
  workspace_id: string;
  state: JobState;
  progress_pct: number;
  files_discovered: number;
  files_scanned: number;
  retry_count: number;
  max_retries: number;
  error_code: string | null;
  error_message: string | null;
  started_at: ISODateString | null;
  completed_at: ISODateString | null;
  cancelled_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface RepositorySummary {
  id: string;
  workspace_id: string;
  name: string;
  source_type: RepositorySourceType;
  source_url: string | null;
  branch: string;
  commit_sha: string | null;
  status: RepositoryStatus;
  file_count: number;
  total_size_bytes: number;
  language_stats: Record<string, number>;
  secrets_findings_count: number;
  secrets_redacted_count: number;
  current_index_version: string | null;
  symbol_count: number;
  chunk_count: number;
  parsing_error_count: number;
  embedding_model: string | null;
  embedding_model_version: string | null;
  embedding_dim: number | null;
  vector_index_version: string | null;
  embedded_chunk_count: number;
  bm25_index_version: string | null;
  last_ingested_at: ISODateString | null;
  last_parsed_at: ISODateString | null;
  last_indexed_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
  latest_job: IndexingJobResponse | null;
}

export interface RepositoryCreateResponse {
  repository: RepositorySummary;
  job: IndexingJobResponse;
}

export interface RepositoryFileItem {
  id: string;
  file_path: string;
  branch: string;
  language: string;
  content_hash: string;
  line_count: number;
  byte_size: number;
  is_excluded: boolean;
  exclusion_reason: string | null;
  secrets_redacted_count: number;
  parser_type: ParserType;
  parse_status: ParseStatus;
  parse_error: string | null;
  symbol_count: number;
  chunk_count: number;
  created_at: ISODateString;
}

export interface SecretFindingItem {
  id: string;
  repository_id: string;
  job_id: string;
  file_path: string;
  line_number: number;
  rule_id: string;
  category: string;
  severity: SecretSeverity;
  scanner: string;
  secret_fingerprint: string;
  redacted_preview: string;
  action_taken: SecretAction;
  remediation: string;
  is_false_positive: boolean;
  false_positive_reason: string | null;
  reviewed_by_user_id: string | null;
  reviewed_at: ISODateString | null;
  created_at: ISODateString;
}

export interface RepositoryDetailResponse extends RepositorySummary {
  jobs: IndexingJobResponse[];
  active_findings_count: number;
  false_positive_findings_count: number;
}

export interface JobProgressEvent {
  event_id: string;
  sequence: number;
  job_id: string;
  repository_id: string;
  state: JobState;
  progress_pct: number;
  files_discovered: number;
  files_scanned: number;
  message?: string;
  error_message: string | null;
  timestamp: ISODateString;
}

export type {
  CodeChunkItem,
  CodeSymbolItem,
  SymbolType,
} from "@/types/parsing";
