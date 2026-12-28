"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Ban,
  Code2,
  Expand,
  GitBranch,
  Loader2,
  MessageSquare,
  Network,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { ArchitectureCanvas } from "@/components/graph/architecture-canvas";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  cancelGraphBuildJob,
  fetchGraphEdges,
  fetchGraphNodeDetail,
  fetchGraphNodeNeighbors,
  fetchGraphNodes,
  fetchRepositoryGraph,
  triggerGraphRebuild,
} from "@/lib/api";
import {
  TERMINAL_GRAPH_BUILD_STATES,
  type GraphEdge,
  type GraphNode,
  type GraphNodeDetailResponse,
  type GraphNodeType,
  type GraphOverviewResponse,
  type GraphRelationshipType,
  type GraphTraversalDirection,
} from "@/types/graph";

const ALL_NODE_TYPES: GraphNodeType[] = [
  "repository",
  "module",
  "file",
  "class",
  "interface",
  "type",
  "function",
  "method",
];

const ALL_REL_TYPES: GraphRelationshipType[] = [
  "CONTAINS",
  "DEFINES",
  "IMPORTS",
  "EXPORTS",
  "CALLS",
  "INHERITS",
  "REFERENCES",
];

export default function ArchitectureGraphExplorerPage() {
  const params = useParams<{ repoId: string }>();
  const repoId = params.repoId;
  const { activeWorkspace, workspaces } = useAuth();

  const [overview, setOverview] = useState<GraphOverviewResponse | null>(null);
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [loadingSubgraph, setLoadingSubgraph] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);

  // Filters & bounded query parameters
  const [searchText, setSearchText] = useState("");
  const [filePathFilter, setFilePathFilter] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");
  const [selectedNodeTypes, setSelectedNodeTypes] = useState<GraphNodeType[]>([
    "file",
    "class",
    "function",
    "method",
    "interface",
    "type",
  ]);
  const [selectedRelTypes, setSelectedRelTypes] = useState<
    GraphRelationshipType[]
  >(["IMPORTS", "EXPORTS", "CALLS", "INHERITS", "REFERENCES", "CONTAINS"]);
  const [direction, setDirection] = useState<GraphTraversalDirection>("both");
  const [maxDepth, setMaxDepth] = useState(1);
  const [maxNodes, setMaxNodes] = useState(40);

  // Loaded bounded graph slice
  const [sidebarNodes, setSidebarNodes] = useState<GraphNode[]>([]);
  const [sidebarTotal, setSidebarTotal] = useState(0);
  const [canvasNodes, setCanvasNodes] = useState<GraphNode[]>([]);
  const [canvasEdges, setCanvasEdges] = useState<GraphEdge[]>([]);
  const [depthMap, setDepthMap] = useState<Record<string, number>>({});
  const [centerNodeId, setCenterNodeId] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);

  // Selection inspector
  const [selectedNodeDetail, setSelectedNodeDetail] =
    useState<GraphNodeDetailResponse | null>(null);
  const [loadingNodeDetail, setLoadingNodeDetail] = useState(false);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdge | null>(null);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);

  const workspaceRole = useMemo(() => {
    if (!activeWorkspace) return "viewer";
    return (
      workspaces.find((w) => w.id === activeWorkspace.id)?.role ?? "viewer"
    );
  }, [activeWorkspace, workspaces]);

  const canRebuild = workspaceRole !== "viewer";

  const isBuildActive = Boolean(
    overview?.latest_build_job &&
      !TERMINAL_GRAPH_BUILD_STATES.has(overview.latest_build_job.status)
  );

  const loadInitialView = useCallback(async () => {
    setLoadingSubgraph(true);
    try {
      const nodeRes = await fetchGraphNodes(repoId, {
        q: searchText.trim() || undefined,
        node_types: selectedNodeTypes.length ? selectedNodeTypes : undefined,
        languages: languageFilter ? [languageFilter] : undefined,
        file_path: filePathFilter.trim() || undefined,
        limit: Math.min(maxNodes, 60),
        offset: 0,
      });
      setSidebarNodes(nodeRes.items);
      setSidebarTotal(nodeRes.total);
      setCanvasNodes(nodeRes.items);
      setDepthMap({});
      setCenterNodeId(null);
      setTruncated(nodeRes.has_more);

      if (nodeRes.items.length > 0) {
        const edgeRes = await fetchGraphEdges(repoId, {
          relation_types: selectedRelTypes.length ? selectedRelTypes : undefined,
          limit: 200,
        });
        const visibleIds = new Set(nodeRes.items.map((n) => n.id));
        setCanvasEdges(
          edgeRes.items.filter(
            (e) =>
              visibleIds.has(e.source_node_id) &&
              visibleIds.has(e.target_node_id)
          )
        );
      } else {
        setCanvasEdges([]);
      }
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load architecture graph nodes."
      );
    } finally {
      setLoadingSubgraph(false);
    }
  }, [
    repoId,
    searchText,
    selectedNodeTypes,
    languageFilter,
    filePathFilter,
    maxNodes,
    selectedRelTypes,
  ]);

  const loadOverview = useCallback(
    async (opts?: { silent?: boolean }) => {
      if (!opts?.silent) {
        setLoadingOverview(true);
      }
      setErrorMessage(null);
      try {
        const data = await fetchRepositoryGraph(repoId);
        setOverview(data);
        if (data.graph_available) {
          await loadInitialView();
        } else {
          setSidebarNodes([]);
          setCanvasNodes([]);
          setCanvasEdges([]);
        }
      } catch (err) {
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Unable to load repository architecture graph."
        );
      } finally {
        if (!opts?.silent) {
          setLoadingOverview(false);
        }
      }
    },
    [repoId, loadInitialView]
  );

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  // Poll overview while a background Celery graph build job is active
  useEffect(() => {
    if (!isBuildActive) return;
    const timer = setInterval(() => {
      void fetchRepositoryGraph(repoId).then((fresh) => {
        setOverview(fresh);
        if (
          fresh.latest_build_job &&
          TERMINAL_GRAPH_BUILD_STATES.has(fresh.latest_build_job.status)
        ) {
          void loadOverview({ silent: true });
        }
      });
    }, 2000);
    return () => clearInterval(timer);
  }, [isBuildActive, repoId, loadOverview]);

  const handleSelectNode = useCallback(
    async (node: GraphNode) => {
      setSelectedEdge(null);
      setLoadingNodeDetail(true);
      try {
        const detail = await fetchGraphNodeDetail(repoId, node.id);
        setSelectedNodeDetail(detail);
      } catch (err) {
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Unable to inspect selected graph node."
        );
      } finally {
        setLoadingNodeDetail(false);
      }
    },
    [repoId]
  );

  const handleExpandNeighborhood = useCallback(
    async (node: GraphNode) => {
      setLoadingSubgraph(true);
      setErrorMessage(null);
      try {
        const res = await fetchGraphNodeNeighbors(repoId, node.id, {
          direction,
          relation_types: selectedRelTypes.length ? selectedRelTypes : undefined,
          max_depth: maxDepth,
          max_nodes: maxNodes,
        });
        setCanvasNodes(res.nodes);
        setCanvasEdges(res.edges);
        setDepthMap(res.depth_by_node_id);
        setCenterNodeId(res.center_node.id);
        setTruncated(res.truncated);
        setInfoMessage(
          `Focused neighborhood around ${node.name} (${res.nodes.length} nodes, ${res.edges.length} edges, depth ${maxDepth}).`
        );
        await handleSelectNode(node);
      } catch (err) {
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to expand node neighborhood."
        );
      } finally {
        setLoadingSubgraph(false);
      }
    },
    [
      repoId,
      direction,
      selectedRelTypes,
      maxDepth,
      maxNodes,
      handleSelectNode,
    ]
  );

  const handleRebuild = async (forceRebuild: boolean) => {
    setRebuilding(true);
    setErrorMessage(null);
    setInfoMessage(null);
    try {
      const res = await triggerGraphRebuild(repoId, forceRebuild);
      setInfoMessage(res.message);
      await loadOverview({ silent: true });
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to start architecture graph build."
      );
    } finally {
      setRebuilding(false);
    }
  };

  const handleCancelBuild = async () => {
    if (!overview?.latest_build_job) return;
    try {
      await cancelGraphBuildJob(repoId, overview.latest_build_job.id);
      setInfoMessage("Graph build cancellation requested.");
      await loadOverview({ silent: true });
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to cancel graph build."
      );
    }
  };

  const toggleNodeType = (nt: GraphNodeType) => {
    setSelectedNodeTypes((prev) =>
      prev.includes(nt) ? prev.filter((x) => x !== nt) : [...prev, nt]
    );
  };

  const toggleRelType = (rt: GraphRelationshipType) => {
    setSelectedRelTypes((prev) =>
      prev.includes(rt) ? prev.filter((x) => x !== rt) : [...prev, rt]
    );
  };

  const nodeNameById = useMemo(() => {
    const map = new Map<string, GraphNode>();
    for (const n of canvasNodes) map.set(n.id, n);
    for (const n of selectedNodeDetail?.related_nodes ?? []) map.set(n.id, n);
    if (selectedNodeDetail?.node) map.set(selectedNodeDetail.node.id, selectedNodeDetail.node);
    return map;
  }, [canvasNodes, selectedNodeDetail]);

  const availableLanguages = useMemo(() => {
    const set = new Set<string>();
    for (const n of sidebarNodes) {
      if (n.language) set.add(n.language);
    }
    return Array.from(set).sort();
  }, [sidebarNodes]);

  return (
    <AppShell>
      <div className="space-y-4">
        {/* A. Header */}
        <GlassCard className="p-5">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                <Link
                  href={`/repos/${repoId}`}
                  className="inline-flex items-center gap-1 hover:text-cyan-200"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  Repository
                </Link>
                <span>/</span>
                <span className="text-cyan-200">Architecture Graph</span>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="font-heading text-2xl font-semibold tracking-[-0.02em] text-white">
                  {overview?.repository_name ?? "Architecture Graph Explorer"}
                </h1>
                <Badge
                  tone={
                    overview?.build_status === "COMPLETED"
                      ? "emerald"
                      : overview?.build_status === "FAILED"
                        ? "rose"
                        : isBuildActive
                          ? "cyan"
                          : "neutral"
                  }
                >
                  {isBuildActive ? (
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : (
                    <Network className="h-3 w-3" aria-hidden="true" />
                  )}
                  {(overview?.build_status ?? "NOT_BUILT").replaceAll("_", " ")}
                </Badge>
                {overview?.is_stale ? (
                  <Badge tone="amber">Stale Graph Version</Badge>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                {overview?.branch ? (
                  <span className="inline-flex items-center gap-1 text-cyan-200">
                    <GitBranch className="h-3 w-3" aria-hidden="true" />
                    {overview.branch}
                  </span>
                ) : null}
                {overview?.current_source_revision ? (
                  <span>rev: {overview.current_source_revision.slice(0, 20)}</span>
                ) : null}
                {overview?.active_version ? (
                  <span>version: {overview.active_version.version_key}</span>
                ) : null}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={`/repos/${repoId}/explorer`}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:border-cyan-400/35 hover:text-white"
              >
                <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
                Code Explorer
              </Link>
              <Link
                href={`/repos/${repoId}/impact`}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-rose-400/35 bg-rose-500/15 px-3 text-xs font-medium text-rose-100 hover:bg-rose-500/25"
              >
                <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                Change Impact
              </Link>
              <Link
                href={`/chat?repoId=${repoId}`}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-emerald-400/35 bg-emerald-500/15 px-3 text-xs font-medium text-emerald-100 hover:bg-emerald-500/25"
              >
                <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                Graph AI Chat
              </Link>
              {isBuildActive && canRebuild ? (
                <Button
                  type="button"
                  variant="glass"
                  size="sm"
                  onClick={() => void handleCancelBuild()}
                  className="h-9 border-amber-400/35 text-amber-200"
                >
                  <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                  Cancel Build
                </Button>
              ) : null}
              {canRebuild ? (
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={rebuilding || isBuildActive}
                  onClick={() => void handleRebuild(Boolean(overview?.graph_available))}
                  className="h-9"
                >
                  {rebuilding || isBuildActive ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {overview?.graph_available ? "Rebuild Graph" : "Build Graph"}
                </Button>
              ) : null}
            </div>
          </div>

          {isBuildActive && overview?.latest_build_job ? (
            <div className="mt-4 space-y-1.5 rounded-xl border border-cyan-400/25 bg-cyan-500/10 p-3">
              <div className="flex items-center justify-between text-xs text-cyan-200">
                <span>
                  Building architecture graph:{" "}
                  {overview.latest_build_job.current_stage.replaceAll("_", " ")}
                </span>
                <span className="font-mono">
                  {overview.latest_build_job.progress_pct}%
                </span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400 transition-all"
                  style={{
                    width: `${Math.max(8, overview.latest_build_job.progress_pct)}%`,
                  }}
                />
              </div>
            </div>
          ) : null}

          {overview?.is_stale && overview.stale_reason ? (
            <div className="mt-3 flex items-start gap-2 rounded-xl border border-amber-400/30 bg-amber-500/10 p-3 text-xs text-amber-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{overview.stale_reason}</span>
            </div>
          ) : null}

          {errorMessage ? (
            <div
              role="alert"
              className="mt-3 flex items-start gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs text-rose-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{errorMessage}</span>
            </div>
          ) : null}

          {infoMessage ? (
            <div className="mt-3 flex items-start gap-2 rounded-xl border border-cyan-400/25 bg-cyan-500/10 p-3 text-xs text-cyan-100">
              <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
              <span>{infoMessage}</span>
            </div>
          ) : null}
        </GlassCard>

        {/* B. Statistics Strip */}
        {overview?.graph_available ? (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:grid-cols-8">
            {[
              { label: "Nodes", val: overview.statistics.total_nodes },
              { label: "Edges", val: overview.statistics.total_edges },
              { label: "Files", val: overview.statistics.files_count },
              { label: "Modules", val: overview.statistics.modules_count },
              { label: "Classes", val: overview.statistics.classes_count },
              { label: "Functions", val: overview.statistics.functions_count },
              { label: "Methods", val: overview.statistics.methods_count },
              {
                label: "Unresolved",
                val: overview.statistics.unresolved_relationships,
              },
            ].map((item) => (
              <GlassCard key={item.label} className="px-3.5 py-2.5">
                <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  {item.label}
                </p>
                <p className="mt-0.5 font-mono text-lg font-medium tabular-nums text-white">
                  {item.val}
                </p>
              </GlassCard>
            ))}
          </div>
        ) : null}

        {/* Main 3-Pane Explorer */}
        {loadingOverview ? (
          <GlassCard className="flex items-center justify-center gap-2 p-16 text-sm text-slate-400">
            <Loader2 className="h-5 w-5 animate-spin text-cyan-300" aria-hidden="true" />
            Loading architecture graph...
          </GlassCard>
        ) : !overview?.graph_available ? (
          <GlassCard className="flex flex-col items-center justify-center space-y-4 p-14 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-violet-500/15 text-violet-300">
              <Network className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="max-w-md space-y-1.5">
              <h2 className="font-heading text-lg font-semibold text-white">
                Architecture Graph Not Built Yet
              </h2>
              <p className="text-xs leading-relaxed text-slate-400">
                Build a versioned NetworkX architecture graph from Stage 3
                Tree-sitter AST records to explore files, classes, methods,
                imports, calls, and enable Graph-Enhanced RAG in AI Chat.
              </p>
            </div>
            {canRebuild ? (
              <Button
                type="button"
                variant="primary"
                disabled={rebuilding || isBuildActive}
                onClick={() => void handleRebuild(false)}
              >
                {rebuilding || isBuildActive ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Network className="h-4 w-4" aria-hidden="true" />
                )}
                Build Architecture Graph
              </Button>
            ) : (
              <p className="text-xs text-slate-500">
                Ask a workspace Member, Admin, or Owner to trigger a graph build.
              </p>
            )}
          </GlassCard>
        ) : (
          <div className="grid gap-4 lg:grid-cols-12">
            {/* C. Left Sidebar: Search, Filters & Bounded Node List */}
            <GlassCard className="flex h-[680px] flex-col gap-3 overflow-hidden p-4 lg:col-span-3">
              <div className="space-y-2">
                <div className="relative">
                  <Search
                    className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400"
                    aria-hidden="true"
                  />
                  <Input
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    placeholder="Search symbol or file..."
                    className="h-8 pl-8 text-xs"
                  />
                </div>
                <Input
                  value={filePathFilter}
                  onChange={(e) => setFilePathFilter(e.target.value)}
                  placeholder="Filter by file path..."
                  className="h-8 text-xs"
                />
                {availableLanguages.length > 0 ? (
                  <select
                    value={languageFilter}
                    onChange={(e) => setLanguageFilter(e.target.value)}
                    aria-label="Filter by language"
                    className="h-8 w-full rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                  >
                    <option value="">All languages</option>
                    {availableLanguages.map((lang) => (
                      <option key={lang} value={lang}>
                        {lang}
                      </option>
                    ))}
                  </select>
                ) : null}
              </div>

              {/* Node Type Filter Pills */}
              <div className="space-y-1">
                <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Node Types
                </p>
                <div className="flex flex-wrap gap-1">
                  {ALL_NODE_TYPES.map((nt) => {
                    const active = selectedNodeTypes.includes(nt);
                    return (
                      <button
                        key={nt}
                        type="button"
                        onClick={() => toggleNodeType(nt)}
                        className={`rounded-md border px-2 py-0.5 font-mono text-[10px] cursor-pointer ${
                          active
                            ? "border-cyan-400/45 bg-cyan-500/15 text-cyan-100"
                            : "border-white/10 bg-white/[0.02] text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {nt}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Relationship Type Filter Pills */}
              <div className="space-y-1">
                <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Relationships
                </p>
                <div className="flex flex-wrap gap-1">
                  {ALL_REL_TYPES.map((rt) => {
                    const active = selectedRelTypes.includes(rt);
                    return (
                      <button
                        key={rt}
                        type="button"
                        onClick={() => toggleRelType(rt)}
                        className={`rounded-md border px-1.5 py-0.5 font-mono text-[9px] cursor-pointer ${
                          active
                            ? "border-violet-400/45 bg-violet-500/15 text-violet-100"
                            : "border-white/10 bg-white/[0.02] text-slate-500 hover:text-slate-300"
                        }`}
                      >
                        {rt}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Bounded Traversal Controls */}
              <div className="grid grid-cols-3 gap-1.5 border-y border-white/10 py-2">
                <div>
                  <label className="block font-mono text-[9px] uppercase text-slate-500">
                    Direction
                  </label>
                  <select
                    value={direction}
                    onChange={(e) =>
                      setDirection(e.target.value as GraphTraversalDirection)
                    }
                    className="mt-0.5 h-7 w-full rounded border border-white/15 bg-[#070B14] px-1 text-[10px] text-slate-200"
                  >
                    <option value="both">Both</option>
                    <option value="outgoing">Outgoing</option>
                    <option value="incoming">Incoming</option>
                  </select>
                </div>
                <div>
                  <label className="block font-mono text-[9px] uppercase text-slate-500">
                    Depth
                  </label>
                  <select
                    value={maxDepth}
                    onChange={(e) => setMaxDepth(Number(e.target.value))}
                    className="mt-0.5 h-7 w-full rounded border border-white/15 bg-[#070B14] px-1 text-[10px] text-slate-200"
                  >
                    {[1, 2, 3].map((d) => (
                      <option key={d} value={d}>
                        {d} hop{d === 1 ? "" : "s"}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block font-mono text-[9px] uppercase text-slate-500">
                    Max Nodes
                  </label>
                  <Input
                    type="number"
                    min={10}
                    max={120}
                    value={maxNodes}
                    onChange={(e) =>
                      setMaxNodes(
                        Math.max(10, Math.min(120, Number(e.target.value) || 40))
                      )
                    }
                    className="mt-0.5 h-7 px-1.5 text-[10px]"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                <Button
                  type="button"
                  variant="glass"
                  size="sm"
                  onClick={() => void loadInitialView()}
                  className="h-7 flex-1 text-[11px]"
                >
                  Apply Filters
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setCenterNodeId(null);
                    setDepthMap({});
                    setSelectedNodeDetail(null);
                    setSelectedEdge(null);
                    setInfoMessage(null);
                    void loadInitialView();
                  }}
                  className="h-7 px-2 text-[11px]"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  Reset
                </Button>
              </div>

              {/* Matching Nodes List */}
              <div className="flex items-center justify-between font-mono text-[10px] text-slate-400">
                <span>
                  Nodes ({sidebarNodes.length} of {sidebarTotal})
                </span>
                <span>Click / Double-click</span>
              </div>
              <div className="flex-1 space-y-1 overflow-y-auto pr-1">
                {sidebarNodes.map((n) => {
                  const active = selectedNodeDetail?.node.id === n.id;
                  return (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => void handleSelectNode(n)}
                      onDoubleClick={() => void handleExpandNeighborhood(n)}
                      className={`w-full rounded-lg border px-2.5 py-1.5 text-left transition-colors cursor-pointer ${
                        active
                          ? "border-cyan-400/40 bg-cyan-500/15 text-white"
                          : "border-white/5 bg-white/[0.02] text-slate-300 hover:border-white/15 hover:bg-white/[0.05]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate font-mono text-[11px] font-medium">
                          {n.name}
                        </span>
                        <span className="shrink-0 font-mono text-[9px] uppercase text-slate-400">
                          {n.node_type}
                        </span>
                      </div>
                      {n.file_path ? (
                        <p className="truncate font-mono text-[9px] text-slate-500">
                          {n.file_path}
                        </p>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </GlassCard>

            {/* D. Main React Flow Canvas */}
            <GlassCard className="relative flex h-[680px] flex-col overflow-hidden p-0 lg:col-span-6">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-white/[0.02] px-4 py-2 text-[11px] text-slate-400">
                <span>
                  Showing <strong className="text-white">{canvasNodes.length}</strong>{" "}
                  nodes ·{" "}
                  <strong className="text-white">{canvasEdges.length}</strong> edges
                  {truncated ? " (bounded view)" : ""}
                </span>
                <span className="font-mono text-[10px]">
                  Solid = Static · Dashed = Inferred · Double-click node to expand
                </span>
              </div>

              <div className="relative flex-1">
                {loadingSubgraph ? (
                  <div className="absolute inset-0 z-10 flex items-center justify-center bg-[#070B14]/70 backdrop-blur-xs">
                    <span className="inline-flex items-center gap-2 rounded-xl border border-white/15 bg-[#0A1020] px-4 py-2 text-xs text-cyan-200">
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      Loading graph slice...
                    </span>
                  </div>
                ) : null}

                {canvasNodes.length === 0 && !loadingSubgraph ? (
                  <div className="flex h-full flex-col items-center justify-center p-8 text-center text-xs text-slate-400">
                    No graph nodes match the current filters. Try clearing your
                    search or enabling more node types.
                  </div>
                ) : (
                  <ArchitectureCanvas
                    nodes={canvasNodes}
                    edges={canvasEdges}
                    selectedNodeId={selectedNodeDetail?.node.id ?? null}
                    selectedEdgeId={selectedEdge?.id ?? null}
                    centerNodeId={centerNodeId}
                    depthByNodeId={depthMap}
                    onSelectNode={(n) => void handleSelectNode(n)}
                    onExpandNode={(n) => void handleExpandNeighborhood(n)}
                    onSelectEdge={(e) => {
                      setSelectedEdge(e);
                    }}
                  />
                )}
              </div>

              <div className="border-t border-white/10 bg-white/[0.02] px-4 py-2 text-[10px] text-slate-500">
                <ShieldAlert
                  className="mr-1 inline h-3 w-3 text-amber-300/80"
                  aria-hidden="true"
                />
                {overview.static_analysis_disclaimer}
              </div>
            </GlassCard>

            {/* E. Right Inspector Panel: Node & Edge Details */}
            <GlassCard className="flex h-[680px] flex-col gap-3 overflow-y-auto p-4 lg:col-span-3">
              <h2 className="font-heading text-sm font-semibold text-white">
                Entity Inspector
              </h2>

              {selectedEdge ? (
                <motion.div
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  className="space-y-3 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <Badge tone="violet">{selectedEdge.relation_type}</Badge>
                    <span className="font-mono text-[11px] text-emerald-300">
                      {Math.round(selectedEdge.confidence * 100)}% confidence
                    </span>
                  </div>

                  <div className="space-y-1.5 rounded-xl border border-white/10 bg-white/[0.03] p-3 font-mono text-[11px]">
                    <p className="text-[10px] uppercase text-slate-500">Source</p>
                    <p className="break-all text-cyan-200">
                      {nodeNameById.get(selectedEdge.source_node_id)?.qualified_name ??
                        selectedEdge.source_node_id}
                    </p>
                    <div className="flex items-center gap-1 py-0.5 text-slate-500">
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                      <span>{selectedEdge.relation_type}</span>
                    </div>
                    <p className="text-[10px] uppercase text-slate-500">Target</p>
                    <p className="break-all text-violet-200">
                      {nodeNameById.get(selectedEdge.target_node_id)?.qualified_name ??
                        selectedEdge.target_node_id}
                    </p>
                  </div>

                  <div className="space-y-1 rounded-xl border border-white/10 bg-[#070B14] p-3 font-mono text-[11px]">
                    <p className="text-[10px] uppercase text-slate-500">
                      Resolution Method
                    </p>
                    <p className="text-slate-200">
                      {selectedEdge.resolution_method}
                    </p>
                    {selectedEdge.source_file_path ? (
                      <>
                        <p className="pt-2 text-[10px] uppercase text-slate-500">
                          Source Location
                        </p>
                        <p className="break-all text-slate-300">
                          {selectedEdge.source_file_path}
                          {selectedEdge.source_line
                            ? `:L${selectedEdge.source_line}`
                            : ""}
                        </p>
                      </>
                    ) : null}
                  </div>
                </motion.div>
              ) : loadingNodeDetail ? (
                <div className="flex items-center gap-2 py-8 text-xs text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
                  Loading entity details...
                </div>
              ) : selectedNodeDetail ? (
                <motion.div
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  className="space-y-3 text-xs"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone="cyan">
                        {selectedNodeDetail.node.node_type}
                      </Badge>
                      {selectedNodeDetail.node.language ? (
                        <Badge tone="neutral">
                          {selectedNodeDetail.node.language}
                        </Badge>
                      ) : null}
                    </div>
                    <h3 className="font-heading text-base font-semibold text-white">
                      {selectedNodeDetail.node.name}
                    </h3>
                    <p className="break-all font-mono text-[10px] text-slate-400">
                      {selectedNodeDetail.node.qualified_name}
                    </p>
                  </div>

                  <div className="space-y-1.5 rounded-xl border border-white/10 bg-[#070B14] p-3 font-mono text-[10px]">
                    {selectedNodeDetail.node.file_path ? (
                      <div>
                        <span className="text-slate-500">File: </span>
                        <span className="break-all text-slate-200">
                          {selectedNodeDetail.node.file_path}
                        </span>
                      </div>
                    ) : null}
                    {selectedNodeDetail.node.start_line ? (
                      <div>
                        <span className="text-slate-500">Lines: </span>
                        <span className="text-cyan-200">
                          L{selectedNodeDetail.node.start_line}
                          {selectedNodeDetail.node.end_line
                            ? `-L${selectedNodeDetail.node.end_line}`
                            : ""}
                        </span>
                      </div>
                    ) : null}
                    <div>
                      <span className="text-slate-500">Graph Version: </span>
                      <span className="text-slate-300">
                        {selectedNodeDetail.graph_version}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      onClick={() =>
                        void handleExpandNeighborhood(selectedNodeDetail.node)
                      }
                      className="h-8 flex-1 text-xs"
                    >
                      <Expand className="h-3.5 w-3.5" aria-hidden="true" />
                      Expand Neighborhood
                    </Button>
                    {selectedNodeDetail.node.file_id ? (
                      <Link
                        href={`/repos/${repoId}/explorer?fileId=${selectedNodeDetail.node.file_id}${
                          selectedNodeDetail.node.start_line
                            ? `&startLine=${selectedNodeDetail.node.start_line}&endLine=${
                                selectedNodeDetail.node.end_line ??
                                selectedNodeDetail.node.start_line
                              }`
                            : ""
                        }`}
                        className="inline-flex h-8 items-center gap-1 rounded-xl border border-cyan-400/35 bg-cyan-500/15 px-3 text-xs font-medium text-cyan-100 hover:bg-cyan-500/25"
                      >
                        <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Code
                      </Link>
                    ) : null}
                  </div>

                  {/* Outgoing Relationships */}
                  <div className="space-y-1.5">
                    <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                      Outgoing ({selectedNodeDetail.outgoing_count})
                    </p>
                    {selectedNodeDetail.outgoing_edges.length === 0 ? (
                      <p className="text-[11px] text-slate-500">None</p>
                    ) : (
                      <div className="space-y-1">
                        {selectedNodeDetail.outgoing_edges.slice(0, 12).map((e) => {
                          const target = nodeNameById.get(e.target_node_id);
                          return (
                            <button
                              key={e.id}
                              type="button"
                              onClick={() => setSelectedEdge(e)}
                              className="flex w-full items-center justify-between gap-2 rounded-lg border border-white/10 bg-white/[0.02] px-2.5 py-1.5 text-left hover:border-cyan-400/30 cursor-pointer"
                            >
                              <span className="truncate font-mono text-[10px] text-slate-200">
                                {target?.name ?? e.target_node_id}
                              </span>
                              <span className="shrink-0 font-mono text-[9px] text-emerald-300">
                                {e.relation_type}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Incoming Relationships */}
                  <div className="space-y-1.5">
                    <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                      Incoming ({selectedNodeDetail.incoming_count})
                    </p>
                    {selectedNodeDetail.incoming_edges.length === 0 ? (
                      <p className="text-[11px] text-slate-500">None</p>
                    ) : (
                      <div className="space-y-1">
                        {selectedNodeDetail.incoming_edges.slice(0, 12).map((e) => {
                          const src = nodeNameById.get(e.source_node_id);
                          return (
                            <button
                              key={e.id}
                              type="button"
                              onClick={() => setSelectedEdge(e)}
                              className="flex w-full items-center justify-between gap-2 rounded-lg border border-white/10 bg-white/[0.02] px-2.5 py-1.5 text-left hover:border-violet-400/30 cursor-pointer"
                            >
                              <span className="truncate font-mono text-[10px] text-slate-200">
                                {src?.name ?? e.source_node_id}
                              </span>
                              <span className="shrink-0 font-mono text-[9px] text-violet-300">
                                {e.relation_type}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </motion.div>
              ) : (
                <div className="flex flex-1 flex-col items-center justify-center text-center text-xs text-slate-500">
                  <Network className="mb-2 h-6 w-6 text-slate-600" aria-hidden="true" />
                  Select any node or edge on the canvas to inspect its static
                  AST metadata, confidence score, and code location.
                </div>
              )}
            </GlassCard>
          </div>
        )}
      </div>
    </AppShell>
  );
}
