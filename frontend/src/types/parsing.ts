import type { ISODateString } from "@/types/auth";
import type {
  IndexingJobResponse,
  ParseStatus,
  ParserType,
  RepositoryStatus,
} from "@/types/repository";

export type SymbolType =
  | "function"
  | "class"
  | "method"
  | "interface"
  | "type"
  | "enum"
  | "property"
  | "module";

export interface ParsingErrorItem {
  file_path: string;
  language: string;
  line_number: number;
  column: number | null;
  message: string;
}

export interface ParsingJobMetadataResponse {
  id: string;
  job_id: string;
  repository_id: string;
  index_version: string;
  parser_engine: string;
  files_total: number;
  files_parsed_ast: number;
  files_fallback_chunked: number;
  files_with_errors: number;
  files_skipped: number;
  symbols_extracted: number;
  chunks_created: number;
  imports_extracted: number;
  relationships_extracted: number;
  parsing_errors: ParsingErrorItem[];
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface ParsingStatusResponse {
  repository_id: string;
  repository_status: RepositoryStatus;
  current_index_version: string | null;
  symbol_count: number;
  chunk_count: number;
  parsing_error_count: number;
  last_parsed_at: ISODateString | null;
  latest_parsing_job: IndexingJobResponse | null;
  metadata: ParsingJobMetadataResponse | null;
}

export interface FileContentResponse {
  file_id: string;
  repository_id: string;
  file_path: string;
  branch: string;
  language: string;
  parser_type: ParserType;
  parse_status: ParseStatus;
  parse_error: string | null;
  line_count: number;
  byte_size: number;
  content_hash: string;
  secrets_redacted_count: number;
  content: string;
}

/**
 * Extracted AST symbol.
 * Line and column numbers are strictly 1-based inclusive (Unicode character columns).
 */
export interface CodeSymbolItem {
  id: string;
  repository_id: string;
  file_id: string;
  name: string;
  qualified_name: string;
  symbol_type: SymbolType;
  language: string;
  parent_symbol_id: string | null;
  start_line: number;
  end_line: number;
  start_column: number;
  end_column: number;
  signature: string | null;
  content_hash: string;
  index_version: string;
  file_path: string;
  parameters: string[];
  docstring: string | null;
  is_exported: boolean;
  citation_location: string;
  created_at: ISODateString;
}

export interface SymbolRelationshipItem {
  id: string;
  source_symbol_id: string;
  target_symbol_id: string | null;
  target_name: string;
  relationship_type: string;
  resolution_status: string;
  line_number: number;
}

/**
 * AST-aware or fallback code chunk.
 * Line numbers (`start_line`, `end_line`) are strictly 1-based inclusive.
 */
export interface CodeChunkItem {
  id: string;
  repository_id: string;
  file_id: string;
  symbol_ids: string[];
  chunk_type: string;
  start_line: number;
  end_line: number;
  content: string;
  content_hash: string;
  token_count: number;
  index_version: string;
  file_path: string;
  branch: string;
  language: string;
  chunk_index: number;
  symbol_name: string | null;
  parent_symbol: string | null;
  embedding_text: string;
  contains_redacted_secrets: boolean;
  citation_location: string;
  metadata: Record<string, unknown>;
  created_at: ISODateString;
}

export interface FileImportItem {
  id: string;
  file_id: string;
  source_module: string;
  imported_names: string[];
  alias: string | null;
  import_kind: string;
  is_relative: boolean;
  line_number: number;
  raw_statement: string;
}

export interface CodeSymbolDetailResponse extends CodeSymbolItem {
  parent_symbol: CodeSymbolItem | null;
  children: CodeSymbolItem[];
  relationships: SymbolRelationshipItem[];
  chunks: CodeChunkItem[];
}
