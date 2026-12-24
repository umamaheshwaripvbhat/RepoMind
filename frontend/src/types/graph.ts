import type { ISODateString } from "@/types/auth";

export type GraphNodeType =
  | "repository"
  | "file"
  | "module"
  | "class"
  | "function"
  | "method"
  | "interface"
  | "type";

export type GraphRelationshipType =
  | "CONTAINS"
  | "IMPORTS"
  | "EXPORTS"
  | "CALLS"
  | "INHERITS"
  | "REFERENCES"
  | "DEFINES";

export type GraphResolutionMethod =
  | "ast_structural"
  | "static_import_resolved"
  | "static_export_declared"
  | "static_same_file"
  | "static_imported_symbol"
  | "static_class_member"
  | "inferred_unique_symbol"
  | "inferred_ambiguous"
  | "unresolved_external"
  | "unresolved_internal";

export type GraphBuildStatus =
  | "QUEUED"
  | "LOADING_PARSED_DATA"
  | "BUILDING_NODES"
  | "RESOLVING_IMPORTS"
  | "RESOLVING_RELATIONSHIPS"
  | "VALIDATING_GRAPH"
  | "PERSISTING_GRAPH"
  | "PUBLISHING_VERSION"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export const TERMINAL_GRAPH_BUILD_STATES: ReadonlySet<GraphBuildStatus> =
  new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export type GraphVersionStatus =
  | "BUILDING"
  | "PUBLISHED"
  | "FAILED"
  | "SUPERSEDED";

export type GraphTraversalDirection = "incoming" | "outgoing" | "both";

export type GraphExpansionStatus =
  | "disabled"
  | "applied"
  | "unavailable"
  | "stale"
  | "no_additional_context"
  | "failed_fallback";

export interface GraphNode {
  id: string;
  repository_id: string;
  workspace_id: string;
  graph_version_id: string;
  file_id: string | null;
  symbol_id: string | null;
  node_type: GraphNodeType;
  name: string;
  qualified_name: string;
  file_path: string | null;
  language: string | null;
  start_line: number | null;
  end_line: number | null;
  start_column: number | null;
  end_column: number | null;
  commit_sha: string | null;
  parser_type: string | null;
  metadata: Record<string, unknown>;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface GraphEdge {
  id: string;
  source_node_id: string;
  target_node_id: string;
  relation_type: GraphRelationshipType;
  repository_id: string;
  graph_version_id: string;
  confidence: number;
  resolution_method: GraphResolutionMethod;
  source_file_path: string | null;
  source_line: number | null;
  metadata: Record<string, unknown>;
  created_at: ISODateString;
}

export interface GraphVersion {
  id: string;
  version_key: string;
  repository_id: string;
  source_revision: string;
  chunk_index_version: string | null;
  node_count: number;
  edge_count: number;
  unresolved_edge_count: number;
  graph_schema_version: string;
  build_status: GraphVersionStatus;
  is_active: boolean;
  build_duration_ms: number;
  created_at: ISODateString;
  published_at: ISODateString | null;
}

export interface GraphBuildJob {
  id: string;
  repository_id: string;
  graph_version_id: string | null;
  source_revision: string | null;
  status: GraphBuildStatus;
  progress_pct: number;
  current_stage: string;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  started_at: ISODateString | null;
  completed_at: ISODateString | null;
  cancelled_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface GraphStatistics {
  total_nodes: number;
  total_edges: number;
  files_count: number;
  modules_count: number;
  classes_count: number;
  functions_count: number;
  methods_count: number;
  interfaces_count: number;
  types_count: number;
  contains_edges: number;
  defines_edges: number;
  import_edges: number;
  export_edges: number;
  call_edges: number;
  inheritance_edges: number;
  reference_edges: number;
  unresolved_relationships: number;
  build_duration_ms: number;
  graph_version: string | null;
}

export interface GraphOverviewResponse {
  repository_id: string;
  repository_name: string;
  branch: string;
  current_source_revision: string | null;
  graph_available: boolean;
  is_stale: boolean;
  stale_reason: string | null;
  active_version: GraphVersion | null;
  latest_build_job: GraphBuildJob | null;
  build_status: GraphBuildStatus | "NOT_BUILT";
  node_count: number;
  edge_count: number;
  statistics: GraphStatistics;
  last_updated_at: ISODateString | null;
  static_analysis_disclaimer: string;
}

export interface GraphNodeListResponse {
  repository_id: string;
  graph_version: string | null;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  items: GraphNode[];
}

export interface GraphNodeDetailResponse {
  node: GraphNode;
  graph_version: string;
  incoming_count: number;
  outgoing_count: number;
  incoming_edges: GraphEdge[];
  outgoing_edges: GraphEdge[];
  related_nodes: GraphNode[];
}

export interface GraphNeighborResponse {
  repository_id: string;
  graph_version: string;
  center_node: GraphNode;
  direction: GraphTraversalDirection;
  max_depth: number;
  max_nodes: number;
  truncated: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  depth_by_node_id: Record<string, number>;
}

export interface GraphEdgeListResponse {
  repository_id: string;
  graph_version: string | null;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  items: GraphEdge[];
}

export interface GraphRebuildResponse {
  repository_id: string;
  job: GraphBuildJob;
  already_up_to_date: boolean;
  message: string;
}

export interface GraphExpansionRequest {
  seed_node_ids?: string[];
  seed_chunk_ids?: string[];
  max_depth?: number;
  max_nodes?: number;
  max_expanded_chunks?: number;
  direction?: GraphTraversalDirection;
  relation_types?: GraphRelationshipType[];
  min_confidence?: number;
}

export interface GraphExpandedChunkInfo {
  chunk_id: string;
  file_id: string;
  file_path: string;
  language: string;
  symbol_name: string | null;
  start_line: number;
  end_line: number;
  seed_node_id: string;
  matched_node_id: string;
  matched_node_name: string;
  matched_node_type: GraphNodeType;
  traversal_depth: number;
  relationship_types: GraphRelationshipType[];
  relationship_path: string[];
  graph_version: string;
  expansion_score: number;
}

export interface GraphExpansionResponse {
  repository_id: string;
  graph_version: string | null;
  status: GraphExpansionStatus;
  warnings: string[];
  seed_node_ids: string[];
  nodes_visited: number;
  edges_traversed: number;
  traversal_latency_ms: number;
  expanded_nodes: GraphNode[];
  traversed_edges: GraphEdge[];
  expanded_chunks: GraphExpandedChunkInfo[];
}
