import type { ISODateString } from "@/types/auth";
import type {
  IndexingJobResponse,
  RepositoryStatus,
} from "@/types/repository";

export type {
  RetrievalFilters,
  RetrievalMode,
  RetrievalRequest,
  RetrievalResponse,
  RetrievalSource,
  RetrievedCodeChunk,
  SearchTimingsMs,
} from "@/types/search";

export interface IndexBuildMetadataResponse {
  id: string;
  job_id: string;
  repository_id: string;
  commit_sha: string | null;
  chunk_index_version: string;
  vector_index_version: string;
  bm25_index_version: string;
  embedding_model: string;
  embedding_model_version: string;
  embedding_dim: number;
  batch_size: number;
  chunks_total: number;
  chunks_embedded: number;
  chunks_reused: number;
  bm25_docs_indexed: number;
  bm25_tokenizer_config: Record<string, unknown>;
  reranker_config: Record<string, unknown>;
  embedding_duration_ms: number;
  bm25_duration_ms: number;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface IndexingStatusResponse {
  repository_id: string;
  repository_status: RepositoryStatus;
  commit_sha: string | null;
  chunk_index_version: string | null;
  vector_index_version: string | null;
  bm25_index_version: string | null;
  bm25_commit_sha: string | null;
  bm25_tokenizer_config: Record<string, unknown>;
  embedding_model: string | null;
  embedding_model_version: string | null;
  embedding_dim: number | null;
  configured_embedding_model: string;
  configured_embedding_model_version: string;
  configured_embedding_dim: number;
  reindex_required: boolean;
  reindex_reason: string | null;
  reranker_config: Record<string, unknown>;
  chunk_count: number;
  embedded_chunk_count: number;
  last_indexed_at: ISODateString | null;
  latest_indexing_job: IndexingJobResponse | null;
  metadata: IndexBuildMetadataResponse | null;
}
