export type RetrievalMode =
  | "vector"
  | "bm25"
  | "hybrid"
  | "hybrid_reranked";

export type RetrievalSource = "vector" | "bm25";

export interface RetrievalFilters {
  branch?: string;
  languages?: string[];
  file_paths?: string[];
  path_prefix?: string | null;
}

export interface RetrievalRequest {
  query: string;
  mode: RetrievalMode;
  top_k?: number;
  candidate_limit?: number;
  rerank_candidate_limit?: number;
  enable_reranker?: boolean | null;
  rrf_k?: number;
  filters?: RetrievalFilters;
}

export interface SearchTimingsMs {
  embed_ms: number;
  vector_ms: number;
  bm25_ms: number;
  rrf_ms: number;
  rerank_ms: number;
  total_ms: number;
}

export interface RetrievedCodeChunk {
  chunk_id: string;
  file_id: string;
  file_path: string;
  language: string;
  symbol_name: string | null;
  start_line: number;
  end_line: number;
  content: string;
  rank: number;
  retrieval_sources: RetrievalSource[];
  dense_score: number | null;
  bm25_score: number | null;
  rrf_score: number | null;
  rerank_score: number | null;
  branch: string;
  chunk_type: string;
  symbol_ids: string[];
  parent_symbol: string | null;
  token_count: number;
  citation_location: string;
  contains_redacted_secrets: boolean;
  vector_rank: number | null;
  bm25_rank: number | null;
}

export interface RetrievalResponse {
  query: string;
  mode: RetrievalMode;
  results: RetrievedCodeChunk[];
  candidate_count: number;
  latency_ms: number;
  embedding_model: string;
  embedding_dimensions: number;
  vector_index_version: string;
  bm25_index_version: string;
  effective_mode: RetrievalMode;
  timings_ms: SearchTimingsMs;
  warnings: string[];
  commit_sha: string | null;
  current_index_version: string | null;
  embedding_model_version: string | null;
  reranker_model: string;
  reranker_applied: boolean;
}
