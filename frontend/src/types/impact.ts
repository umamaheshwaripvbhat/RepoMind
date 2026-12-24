import type { ISODateString } from "@/types/auth";
import type {
  GraphNodeType,
  GraphRelationshipType,
  GraphResolutionMethod,
} from "@/types/graph";
import type { SymbolType } from "@/types/parsing";

export type ChangeSourceType =
  | "git_diff"
  | "manual_selection"
  | "unified_diff";

export type ChangeType =
  | "added"
  | "modified"
  | "deleted"
  | "renamed"
  | "signature_changed";

export type ImpactAnalysisStatus =
  | "QUEUED"
  | "LOADING_CHANGE_SET"
  | "RESOLVING_CHANGED_SYMBOLS"
  | "LOADING_GRAPH_VERSIONS"
  | "BUILDING_SEED_SET"
  | "TRAVERSING_DEPENDENCIES"
  | "CLASSIFYING_IMPACT"
  | "DISCOVERING_TESTS"
  | "DISCOVERING_APIS"
  | "BUILDING_EXPLANATIONS"
  | "PERSISTING_RESULTS"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export const TERMINAL_IMPACT_ANALYSIS_STATES: ReadonlySet<ImpactAnalysisStatus> =
  new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export type ImpactLevel =
  | "CRITICAL"
  | "HIGH"
  | "MEDIUM"
  | "LOW"
  | "UNRESOLVED";

export type ImpactType =
  | "direct"
  | "indirect"
  | "structural_container"
  | "unresolved";

export type ImpactGraphNodeRole =
  | "seed"
  | "direct"
  | "indirect"
  | "unresolved"
  | "test";

export type TestRecommendationType =
  | "DIRECT_TEST_CANDIDATE"
  | "DEPENDENCY_TEST_CANDIDATE"
  | "RELATED_TEST_CANDIDATE"
  | "UNRESOLVED_TEST_COVERAGE";

export type PublicInterfaceChangeType =
  | "public_api_change"
  | "exported_interface_change"
  | "function_signature_change"
  | "internal_implementation_change"
  | "dependency_only_change";

export interface RelationshipHop {
  source_node_id: string;
  source_name: string;
  source_type: GraphNodeType;
  target_node_id: string;
  target_name: string;
  target_type: GraphNodeType;
  relation_type: GraphRelationshipType;
  confidence: number;
  resolution_method: GraphResolutionMethod;
  source_file_path: string | null;
  source_line: number | null;
}

export interface ImpactEvidence {
  graph_version: string | null;
  seed_node_id: string | null;
  seed_qualified_name: string | null;
  source_file_path: string | null;
  source_line: number | null;
  resolution_methods: string[];
  path_count: number;
  is_public_interface: boolean;
  snippet_preview: string | null;
  extra: Record<string, unknown>;
}

/**
 * Normalized change item enforcing path semantics:
 * - added:             old_file_path = null,   new_file_path = string
 * - modified:          old_file_path = string, new_file_path = string
 * - deleted:           old_file_path = string, new_file_path = null
 * - renamed:           old_file_path = string, new_file_path = string (different)
 * - signature_changed: old_file_path = string, new_file_path = string
 */
export interface ChangeSetItem {
  change_id: string;
  file_id: string | null;
  old_file_path: string | null;
  new_file_path: string | null;
  change_type: ChangeType;
  language: string | null;
  symbol_id: string | null;
  qualified_symbol_name: string | null;
  symbol_type: SymbolType | null;
  old_start_line: number | null;
  old_end_line: number | null;
  new_start_line: number | null;
  new_end_line: number | null;
  metadata: Record<string, unknown>;
}

export interface ChangeSet {
  id: string;
  repository_id: string;
  workspace_id: string;
  source_type: ChangeSourceType;
  base_revision: string | null;
  target_revision: string | null;
  changes: ChangeSetItem[];
  changed_file_count: number;
  changed_symbol_count: number;
  created_by: string | null;
  created_at: ISODateString;
}

export interface ManualChangeInput {
  file_id?: string | null;
  file_path: string;
  symbol_id?: string | null;
  qualified_symbol_name?: string | null;
  symbol_name?: string | null;
  change_type?: ChangeType;
  start_line?: number | null;
  end_line?: number | null;
}

export interface ImpactAnalysisConfig {
  max_depth?: number;
  max_nodes?: number;
  max_edges?: number;
  min_confidence?: number;
  allowed_relationship_types?: GraphRelationshipType[] | null;
  enable_ai_explanation?: boolean;
}

interface ImpactAnalysisRequestBase {
  config?: ImpactAnalysisConfig;
  idempotency_key?: string | null;
}

export interface GitDiffImpactAnalysisRequest
  extends ImpactAnalysisRequestBase {
  source_type: "git_diff";
  base_revision: string;
  target_revision: string;
}

export interface ManualSelectionImpactAnalysisRequest
  extends ImpactAnalysisRequestBase {
  source_type: "manual_selection";
  manual_changes: [ManualChangeInput, ...ManualChangeInput[]];
}

export interface UnifiedDiffImpactAnalysisRequest
  extends ImpactAnalysisRequestBase {
  source_type: "unified_diff";
  unified_diff: string;
}

export type ImpactAnalysisRequest =
  | GitDiffImpactAnalysisRequest
  | ManualSelectionImpactAnalysisRequest
  | UnifiedDiffImpactAnalysisRequest;

export interface ImpactAnalysisResponse {
  id: string;
  repository_id: string;
  workspace_id: string;
  created_by: string | null;
  status: ImpactAnalysisStatus;
  current_stage: string;
  progress_pct: number;
  analysis_type: ChangeSourceType;
  base_revision: string | null;
  target_revision: string | null;
  base_graph_version_id: string | null;
  target_graph_version_id: string | null;
  total_changed_files: number;
  total_changed_symbols: number;
  total_affected_nodes: number;
  total_affected_files: number;
  total_affected_modules: number;
  direct_impact_count: number;
  indirect_impact_count: number;
  critical_impact_count: number;
  high_impact_count: number;
  medium_impact_count: number;
  low_impact_count: number;
  unresolved_count: number;
  test_recommendations_count: number;
  api_endpoints_count: number;
  nodes_visited: number;
  edges_traversed: number;
  analysis_duration_ms: number;
  summary: string | null;
  warnings: string[];
  error_code: string | null;
  error_message: string | null;
  events_url: string;
  started_at: ISODateString | null;
  completed_at: ISODateString | null;
  cancelled_at: ISODateString | null;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface ChangeImpactItem {
  id: string;
  analysis_id: string;
  affected_node_id: string;
  affected_file_id: string | null;
  entity_name: string;
  qualified_name: string;
  node_type: GraphNodeType;
  file_path: string | null;
  language: string | null;
  start_line: number | null;
  end_line: number | null;
  impact_level: ImpactLevel;
  impact_type: ImpactType;
  impact_score: number;
  confidence: number;
  traversal_depth: number;
  primary_relationship_type: GraphRelationshipType | null;
  relationship_path: RelationshipHop[];
  alternate_paths: RelationshipHop[][];
  evidence: ImpactEvidence;
  explanation: string;
  created_at: ISODateString;
}

export interface ChangeImpactTestRecommendation {
  id: string;
  analysis_id: string;
  test_file_id: string | null;
  test_file_path: string;
  test_name: string | null;
  recommendation_type: TestRecommendationType;
  confidence: number;
  evidence: ImpactEvidence;
  reason: string;
  created_at: ISODateString;
}

export interface ChangeImpactApiEndpoint {
  id: string;
  analysis_id: string;
  affected_node_id: string | null;
  http_method: string | null;
  route_path: string | null;
  interface_change_type: PublicInterfaceChangeType;
  source_file_id: string | null;
  source_file_path: string;
  start_line: number | null;
  end_line: number | null;
  related_symbol: string | null;
  confidence: number;
  relationship_path: RelationshipHop[];
  evidence: ImpactEvidence;
  created_at: ISODateString;
}

export interface ImpactGraphNodeView {
  id: string;
  name: string;
  qualified_name: string;
  node_type: GraphNodeType;
  role: ImpactGraphNodeRole;
  impact_level: ImpactLevel | null;
  impact_score: number | null;
  confidence: number;
  depth: number;
  file_id: string | null;
  file_path: string | null;
  start_line: number | null;
  end_line: number | null;
}

export interface ImpactGraphEdgeView {
  id: string;
  source_node_id: string;
  target_node_id: string;
  relation_type: GraphRelationshipType;
  confidence: number;
  resolution_method: GraphResolutionMethod;
  source_file_path: string | null;
  source_line: number | null;
}

export interface ImpactAnalysisDetailResponse extends ImpactAnalysisResponse {
  repository_name: string;
  target_graph_version_key: string | null;
  base_graph_version_key: string | null;
  change_set_metadata: Record<string, unknown>;
  stage_timings_ms: Record<string, number>;
  ai_explanation: string | null;
  ai_explanation_metadata: Record<string, unknown>;
  scoring_methodology: string;
  static_analysis_disclaimer: string;
  graph_nodes: ImpactGraphNodeView[];
  graph_edges: ImpactGraphEdgeView[];
}

export interface ImpactAnalysisListResponse {
  repository_id: string;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  items: ImpactAnalysisResponse[];
}

export interface ImpactAnalysisItemsResponse {
  analysis_id: string;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  items: ChangeImpactItem[];
}

export interface ImpactAnalysisTestsResponse {
  analysis_id: string;
  total: number;
  message: string | null;
  items: ChangeImpactTestRecommendation[];
}

export interface ImpactAnalysisApisResponse {
  analysis_id: string;
  total: number;
  discovery_note: string | null;
  items: ChangeImpactApiEndpoint[];
}

export interface ImpactAnalysisProgressEvent {
  event_id: string;
  sequence: number;
  analysis_id: string;
  repository_id: string;
  status: ImpactAnalysisStatus;
  stage: string;
  progress_pct: number;
  message: string;
  error_message: string | null;
  timestamp: ISODateString;
}
