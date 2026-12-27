"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Ban,
  CheckCircle2,
  Code2,
  ExternalLink,
  FileCode2,
  FileDiff,
  Flame,
  FlaskConical,
  GitBranch,
  GitCompare,
  History,
  Layers,
  Loader2,
  MessageSquare,
  Network,
  Play,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Webhook,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { ImpactGraphCanvas } from "@/components/impact/impact-graph-canvas";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  cancelImpactAnalysis,
  createImpactAnalysis,
  deleteImpactAnalysis,
  fetchFileSymbols,
  fetchImpactAnalysisApis,
  fetchImpactAnalysisDetail,
  fetchImpactAnalysisItems,
  fetchImpactAnalysisTests,
  fetchRepositoryDetail,
  fetchRepositoryFiles,
  listImpactAnalyses,
  subscribeToImpactEvents,
} from "@/lib/api";
import {
  TERMINAL_IMPACT_ANALYSIS_STATES,
  type ChangeImpactApiEndpoint,
  type ChangeImpactItem,
  type ChangeImpactTestRecommendation,
  type ChangeSourceType,
  type ChangeType,
  type ImpactAnalysisDetailResponse,
  type ImpactAnalysisProgressEvent,
  type ImpactAnalysisResponse,
  type ImpactGraphEdgeView,
  type ImpactGraphNodeView,
  type ImpactLevel,
  type ImpactType,
  type ManualChangeInput,
} from "@/types/impact";
import type { CodeSymbolItem } from "@/types/parsing";
import type {
  RepositoryDetailResponse,
  RepositoryFileItem,
} from "@/types/repository";

const IMPACT_LEVEL_TONE: Record<
  ImpactLevel,
  "rose" | "amber" | "violet" | "cyan" | "neutral"
> = {
  CRITICAL: "rose",
  HIGH: "amber",
  MEDIUM: "violet",
  LOW: "cyan",
  UNRESOLVED: "neutral",
};

function ImpactDashboardContent() {
  const params = useParams<{ repoId: string }>();
  const { workspaces } = useAuth();
  const repoId = params.repoId;

  const [repo, setRepo] = useState<RepositoryDetailResponse | null>(null);
  const [repoFiles, setRepoFiles] = useState<RepositoryFileItem[]>([]);
  const [analyses, setAnalyses] = useState<ImpactAnalysisResponse[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ImpactAnalysisDetailResponse | null>(
    null
  );
  const [items, setItems] = useState<ChangeImpactItem[]>([]);
  const [itemsTotal, setItemsTotal] = useState(0);
  const [tests, setTests] = useState<ChangeImpactTestRecommendation[]>([]);
  const [testsMessage, setTestsMessage] = useState<string | null>(null);
  const [apis, setApis] = useState<ChangeImpactApiEndpoint[]>([]);
  const [apiNote, setApiNote] = useState<string | null>(null);

  const [loadingPage, setLoadingPage] = useState(true);
  const [loadingReport, setLoadingReport] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [showNewForm, setShowNewForm] = useState(true);
  const [liveProgress, setLiveProgress] =
    useState<ImpactAnalysisProgressEvent | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [infoBanner, setInfoBanner] = useState<string | null>(null);

  // Input form state
  const [sourceType, setSourceType] =
    useState<ChangeSourceType>("manual_selection");
  const [baseRevision, setBaseRevision] = useState("HEAD~1");
  const [targetRevision, setTargetRevision] = useState("HEAD");
  const [unifiedDiff, setUnifiedDiff] = useState("");
  const [selectedFileId, setSelectedFileId] = useState<string>("");
  const [fileSymbols, setFileSymbols] = useState<CodeSymbolItem[]>([]);
  const [selectedSymbolId, setSelectedSymbolId] = useState<string>("");
  const [manualChangeType, setManualChangeType] =
    useState<ChangeType>("modified");
  const [manualDrafts, setManualDrafts] = useState<ManualChangeInput[]>([]);
  const [maxDepth, setMaxDepth] = useState(3);
  const [minConfidence, setMinConfidence] = useState(0.3);
  const [enableAiExplanation, setEnableAiExplanation] = useState(false);

  // Table & inspector filters
  const [levelFilter, setLevelFilter] = useState<ImpactLevel | "">("");
  const [typeFilter, setTypeFilter] = useState<ImpactType | "">("");
  const [searchText, setSearchText] = useState("");
  const [selectedNode, setSelectedNode] = useState<ImpactGraphNodeView | null>(
    null
  );
  const [selectedEdge, setSelectedEdge] = useState<ImpactGraphEdgeView | null>(
    null
  );
  const [selectedItem, setSelectedItem] = useState<ChangeImpactItem | null>(
    null
  );

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === repo?.workspace_id) ?? null,
    [workspaces, repo?.workspace_id]
  );
  const canCreate = activeWorkspace ? activeWorkspace.role !== "viewer" : true;
  const canDelete =
    activeWorkspace?.role === "owner" || activeWorkspace?.role === "admin";

  const isRunning = Boolean(
    detail && !TERMINAL_IMPACT_ANALYSIS_STATES.has(detail.status)
  );

  const loadReport = useCallback(
    async (analysisId: string) => {
      setLoadingReport(true);
      setErrorBanner(null);
      try {
        const [dRes, iRes, tRes, aRes] = await Promise.all([
          fetchImpactAnalysisDetail(repoId, analysisId),
          fetchImpactAnalysisItems(repoId, analysisId, {
            impact_level: levelFilter || undefined,
            impact_type: typeFilter || undefined,
            q: searchText.trim() || undefined,
            limit: 100,
          }),
          fetchImpactAnalysisTests(repoId, analysisId),
          fetchImpactAnalysisApis(repoId, analysisId),
        ]);
        setDetail(dRes);
        setItems(iRes.items);
        setItemsTotal(iRes.total);
        setTests(tRes.items);
        setTestsMessage(tRes.message);
        setApis(aRes.items);
        setApiNote(aRes.discovery_note);
        if (iRes.items.length > 0 && !selectedItem) {
          setSelectedItem(iRes.items[0]);
        }
      } catch (err) {
        setErrorBanner(
          err instanceof ApiClientError
            ? err.message
            : "Unable to load change-impact report."
        );
      } finally {
        setLoadingReport(false);
      }
    },
    [repoId, levelFilter, typeFilter, searchText, selectedItem]
  );

  const loadInitial = useCallback(async () => {
    setLoadingPage(true);
    setErrorBanner(null);
    try {
      const [repoData, filesData, histData] = await Promise.all([
        fetchRepositoryDetail(repoId),
        fetchRepositoryFiles(repoId),
        listImpactAnalyses(repoId, { limit: 20 }),
      ]);
      setRepo(repoData);
      const activeFiles = filesData.filter((f) => !f.is_excluded);
      setRepoFiles(activeFiles);
      if (activeFiles.length > 0 && !selectedFileId) {
        setSelectedFileId(activeFiles[0].id);
      }
      setAnalyses(histData.items);
      if (histData.items.length > 0) {
        const latestId = histData.items[0].id;
        setSelectedId(latestId);
        setShowNewForm(false);
      }
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load Change-Impact Analysis workspace."
      );
    } finally {
      setLoadingPage(false);
    }
  }, [repoId, selectedFileId]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  useEffect(() => {
    if (selectedId) {
      void loadReport(selectedId);
    }
  }, [selectedId, loadReport]);

  // Load symbols for the currently chosen file in Manual Selection mode
  useEffect(() => {
    if (!selectedFileId) {
      setFileSymbols([]);
      return;
    }
    let active = true;
    void fetchFileSymbols(repoId, selectedFileId)
      .then((syms) => {
        if (active) {
          setFileSymbols(syms);
          setSelectedSymbolId("");
        }
      })
      .catch(() => {
        if (active) setFileSymbols([]);
      });
    return () => {
      active = false;
    };
  }, [repoId, selectedFileId]);

  // Subscribe to SSE progress when an analysis is running
  useEffect(() => {
    if (!detail || TERMINAL_IMPACT_ANALYSIS_STATES.has(detail.status)) {
      return;
    }
    const unsub = subscribeToImpactEvents(repoId, detail.id, {
      onProgress: (ev) => {
        setLiveProgress(ev);
      },
      onDone: () => {
        setLiveProgress(null);
        void loadReport(detail.id);
        void listImpactAnalyses(repoId, { limit: 20 }).then((h) =>
          setAnalyses(h.items)
        );
      },
    });
    return unsub;
  }, [repoId, detail, loadReport]);

  const handleAddManualChange = () => {
    const file = repoFiles.find((f) => f.id === selectedFileId);
    if (!file) return;
    const sym = fileSymbols.find((s) => s.id === selectedSymbolId) ?? null;
    const next: ManualChangeInput = {
      file_id: file.id,
      file_path: file.file_path,
      symbol_id: sym?.id ?? null,
      qualified_symbol_name: sym?.qualified_name ?? null,
      symbol_name: sym?.name ?? null,
      change_type: manualChangeType,
      start_line: sym?.start_line ?? null,
      end_line: sym?.end_line ?? null,
    };
    setManualDrafts((prev) => [...prev, next]);
  };

  const handleSubmitAnalysis = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorBanner(null);
    setInfoBanner(null);

    let effectiveManual = manualDrafts;
    if (sourceType === "manual_selection" && effectiveManual.length === 0) {
      const file = repoFiles.find((f) => f.id === selectedFileId);
      if (!file) {
        setErrorBanner("Select at least one changed file or symbol.");
        return;
      }
      const sym = fileSymbols.find((s) => s.id === selectedSymbolId) ?? null;
      effectiveManual = [
        {
          file_id: file.id,
          file_path: file.file_path,
          symbol_id: sym?.id ?? null,
          qualified_symbol_name: sym?.qualified_name ?? null,
          symbol_name: sym?.name ?? null,
          change_type: manualChangeType,
          start_line: sym?.start_line ?? null,
          end_line: sym?.end_line ?? null,
        },
      ];
    }

    if (
      sourceType === "git_diff" &&
      (!baseRevision.trim() || !targetRevision.trim())
    ) {
      setErrorBanner("Enter both base and target Git revisions.");
      return;
    }

    if (sourceType === "unified_diff" && !unifiedDiff.trim()) {
      setErrorBanner("Paste a unified diff patch before starting analysis.");
      return;
    }

    setSubmitting(true);
    try {
      const config = {
        max_depth: maxDepth,
        min_confidence: minConfidence,
        enable_ai_explanation: enableAiExplanation,
      };
      const payload =
        sourceType === "git_diff"
          ? {
              source_type: "git_diff" as const,
              base_revision: baseRevision.trim(),
              target_revision: targetRevision.trim(),
              config,
            }
          : sourceType === "unified_diff"
            ? {
                source_type: "unified_diff" as const,
                unified_diff: unifiedDiff,
                config,
              }
            : {
                source_type: "manual_selection" as const,
                manual_changes: effectiveManual as [
                  ManualChangeInput,
                  ...ManualChangeInput[],
                ],
                config,
              };
      const created = await createImpactAnalysis(repoId, payload);
      setInfoBanner(
        `Change-impact analysis queued (${created.status}). Streaming dependency propagation...`
      );
      setShowNewForm(false);
      setSelectedNode(null);
      setSelectedEdge(null);
      setSelectedItem(null);
      setAnalyses((prev) => [
        created,
        ...prev.filter((a) => a.id !== created.id),
      ]);
      setSelectedId(created.id);
      await loadReport(created.id);
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Failed to start Change-Impact Analysis."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancel = async () => {
    if (!detail) return;
    try {
      await cancelImpactAnalysis(repoId, detail.id);
      setInfoBanner("Change-impact analysis cancelled.");
      await loadReport(detail.id);
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError ? err.message : "Unable to cancel run."
      );
    }
  };

  const handleDelete = async (analysisId: string) => {
    try {
      await deleteImpactAnalysis(repoId, analysisId);
      setAnalyses((prev) => prev.filter((a) => a.id !== analysisId));
      if (selectedId === analysisId) {
        setSelectedId(null);
        setDetail(null);
        setItems([]);
        setTests([]);
        setApis([]);
      }
      setInfoBanner("Change-impact analysis deleted.");
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError ? err.message : "Unable to delete report."
      );
    }
  };

  return (
    <AppShell>
      <div className="space-y-6">
        {/* Top Breadcrumb & Header */}
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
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
              <span className="text-slate-200">Change-Impact Analysis</span>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="font-heading text-2xl font-semibold tracking-[-0.02em] text-white sm:text-[28px]">
                {repo?.name ?? "Change-Impact Analysis"}
              </h1>
              {detail ? (
                <Badge
                  tone={
                    detail.status === "COMPLETED"
                      ? "emerald"
                      : detail.status === "FAILED"
                        ? "rose"
                        : detail.status === "CANCELLED"
                          ? "amber"
                          : "cyan"
                  }
                >
                  {isRunning ? (
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : (
                    <Activity className="h-3 w-3" aria-hidden="true" />
                  )}
                  {detail.status}
                </Badge>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
              {detail?.base_revision || detail?.target_revision ? (
                <span className="inline-flex items-center gap-1 text-cyan-200">
                  <GitBranch className="h-3 w-3" aria-hidden="true" />
                  {detail.base_revision ?? "current"} →{" "}
                  {detail.target_revision ?? "active"}
                </span>
              ) : null}
              {detail?.target_graph_version_key ? (
                <span>graph: {detail.target_graph_version_key}</span>
              ) : null}
              {detail ? <span>{detail.analysis_duration_ms} ms</span> : null}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Link
              href={`/repos/${repoId}/architecture`}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-sky-400/35 bg-sky-500/15 px-3 text-xs font-medium text-sky-100 hover:bg-sky-500/25"
            >
              <Network className="h-3.5 w-3.5" aria-hidden="true" />
              Architecture Graph
            </Link>
            <Link
              href={`/repos/${repoId}/explorer`}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-3 text-xs font-medium text-slate-200 hover:border-cyan-400/35"
            >
              <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
              Explorer
            </Link>
            <Link
              href={`/chat?repoId=${repoId}`}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-emerald-400/35 bg-emerald-500/15 px-3 text-xs font-medium text-emerald-100 hover:bg-emerald-500/25"
            >
              <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
              AI Chat
            </Link>
            {canCreate ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={() => setShowNewForm((prev) => !prev)}
                className="h-9"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                {showNewForm ? "Hide Builder" : "New Analysis"}
              </Button>
            ) : null}
          </div>
        </div>

        {/* Alerts */}
        {errorBanner ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorBanner}</span>
          </div>
        ) : null}
        {infoBanner ? (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-xl border border-cyan-400/30 bg-cyan-500/10 p-3.5 text-xs text-cyan-100"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{infoBanner}</span>
          </div>
        ) : null}

        {/* Analysis Input Panel */}
        {showNewForm && canCreate ? (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
          >
            <GlassCard className="space-y-4 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="font-heading text-base font-semibold text-white">
                    Configure Change-Impact Analysis
                  </h2>
                  <p className="text-xs text-slate-400">
                    Analyze reverse dependency propagation from changed files,
                    symbols, Git revisions, or a validated unified diff.
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(
                    [
                      {
                        id: "manual_selection",
                        label: "Manual Files & Symbols",
                        icon: FileCode2,
                      },
                      {
                        id: "git_diff",
                        label: "Git Revisions",
                        icon: GitCompare,
                      },
                      {
                        id: "unified_diff",
                        label: "Unified Diff",
                        icon: FileDiff,
                      },
                    ] as const
                  ).map((tab) => {
                    const Icon = tab.icon;
                    const active = sourceType === tab.id;
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => setSourceType(tab.id)}
                        className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                          active
                            ? "border-cyan-400/50 bg-cyan-500/15 text-cyan-100"
                            : "border-white/10 bg-white/[0.03] text-slate-400 hover:text-white"
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                        {tab.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <form onSubmit={(e) => void handleSubmitAnalysis(e)} className="space-y-4">
                {sourceType === "manual_selection" ? (
                  <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.02] p-4">
                    <p className="text-[11px] text-cyan-200/90">
                      Input Mode: <strong>Manual Change Selection</strong> —
                      select one or more files or AST symbols to evaluate their
                      reverse dependency blast radius.
                    </p>
                    <div className="grid gap-3 md:grid-cols-4">
                      <div className="space-y-1 md:col-span-2">
                        <label
                          htmlFor="impact-file-select"
                          className="block font-mono text-[10px] uppercase text-slate-400"
                        >
                          Changed File
                        </label>
                        <select
                          id="impact-file-select"
                          value={selectedFileId}
                          onChange={(e) => setSelectedFileId(e.target.value)}
                          className="h-9 w-full rounded-xl border border-white/15 bg-[#070B14] px-3 text-xs text-slate-200"
                        >
                          {repoFiles.map((f) => (
                            <option key={f.id} value={f.id}>
                              {f.file_path} ({f.language})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor="impact-symbol-select"
                          className="block font-mono text-[10px] uppercase text-slate-400"
                        >
                          Symbol (Optional)
                        </label>
                        <select
                          id="impact-symbol-select"
                          value={selectedSymbolId}
                          onChange={(e) => setSelectedSymbolId(e.target.value)}
                          className="h-9 w-full rounded-xl border border-white/15 bg-[#070B14] px-3 text-xs text-slate-200"
                        >
                          <option value="">Entire file</option>
                          {fileSymbols.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name} ({s.symbol_type} L{s.start_line})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="flex items-end gap-2">
                        <div className="flex-1 space-y-1">
                          <label
                            htmlFor="impact-change-type"
                            className="block font-mono text-[10px] uppercase text-slate-400"
                          >
                            Change Type
                          </label>
                          <select
                            id="impact-change-type"
                            value={manualChangeType}
                            onChange={(e) =>
                              setManualChangeType(e.target.value as ChangeType)
                            }
                            className="h-9 w-full rounded-xl border border-white/15 bg-[#070B14] px-2.5 text-xs text-slate-200"
                          >
                            <option value="modified">Modified</option>
                            <option value="signature_changed">
                              Signature Changed
                            </option>
                            <option value="deleted">Deleted</option>
                            <option value="added">Added</option>
                            <option value="renamed">Renamed</option>
                          </select>
                        </div>
                        <Button
                          type="button"
                          variant="glass"
                          size="sm"
                          onClick={handleAddManualChange}
                          className="h-9"
                        >
                          Add
                        </Button>
                      </div>
                    </div>

                    {manualDrafts.length > 0 ? (
                      <div className="flex flex-wrap gap-2 pt-1">
                        {manualDrafts.map((d, idx) => (
                          <span
                            key={`${d.file_path}-${idx}`}
                            className="inline-flex items-center gap-2 rounded-lg border border-cyan-400/30 bg-cyan-500/10 px-2.5 py-1 font-mono text-[11px] text-cyan-100"
                          >
                            {d.qualified_symbol_name || d.file_path} (
                            {d.change_type})
                            <button
                              type="button"
                              onClick={() =>
                                setManualDrafts((prev) =>
                                  prev.filter((_, i) => i !== idx)
                                )
                              }
                              className="text-slate-400 hover:text-rose-300 cursor-pointer"
                              aria-label="Remove item"
                            >
                              ×
                            </button>
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ) : sourceType === "git_diff" ? (
                  <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.02] p-4">
                    <p className="text-[11px] text-cyan-200/90">
                      Input Mode: <strong>Git Revision Comparison</strong> —
                      compares two validated commits/refs inside a Git-backed
                      repository checkout (read-only).
                    </p>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="space-y-1">
                        <label
                          htmlFor="impact-base-rev"
                          className="block font-mono text-[10px] uppercase text-slate-400"
                        >
                          Base Revision
                        </label>
                        <Input
                          id="impact-base-rev"
                          value={baseRevision}
                          onChange={(e) => setBaseRevision(e.target.value)}
                          placeholder="e.g., main or HEAD~1"
                        />
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor="impact-target-rev"
                          className="block font-mono text-[10px] uppercase text-slate-400"
                        >
                          Target Revision
                        </label>
                        <Input
                          id="impact-target-rev"
                          value={targetRevision}
                          onChange={(e) => setTargetRevision(e.target.value)}
                          placeholder="e.g., HEAD or feature-branch"
                        />
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2 rounded-xl border border-white/10 bg-white/[0.02] p-4">
                    <p className="text-[11px] text-cyan-200/90">
                      Input Mode: <strong>Unified Diff Patch</strong> — parsed
                      statically for changed files and line ranges (never
                      applied or executed).
                    </p>
                    <textarea
                      value={unifiedDiff}
                      onChange={(e) => setUnifiedDiff(e.target.value)}
                      rows={5}
                      placeholder={
                        "--- a/app/auth.py\n+++ b/app/auth.py\n@@ -8,3 +8,4 @@\n def authenticate_user(...):"
                      }
                      className="w-full rounded-xl border border-white/15 bg-[#070B14] p-3 font-mono text-xs text-slate-200 focus:border-cyan-400/50 focus:outline-none"
                    />
                  </div>
                )}

                {/* Bounded Traversal Settings & Submit */}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
                    <label className="inline-flex items-center gap-2">
                      <span className="font-mono text-[10px] uppercase text-slate-400">
                        Max Depth
                      </span>
                      <select
                        value={maxDepth}
                        onChange={(e) => setMaxDepth(Number(e.target.value))}
                        className="h-8 rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                      >
                        {[1, 2, 3, 4, 5].map((d) => (
                          <option key={d} value={d}>
                            {d} hop{d === 1 ? "" : "s"}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="inline-flex items-center gap-2">
                      <span className="font-mono text-[10px] uppercase text-slate-400">
                        Min Confidence
                      </span>
                      <input
                        type="number"
                        min={0}
                        max={1}
                        step={0.1}
                        value={minConfidence}
                        onChange={(e) =>
                          setMinConfidence(Number(e.target.value))
                        }
                        className="h-8 w-16 rounded-lg border border-white/15 bg-[#070B14] px-2 font-mono text-xs text-slate-200"
                      />
                    </label>
                    <label className="inline-flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={enableAiExplanation}
                        onChange={(e) =>
                          setEnableAiExplanation(e.target.checked)
                        }
                        className="h-3.5 w-3.5 accent-cyan-400"
                      />
                      <span>Optional AI Grounded Summary</span>
                    </label>
                  </div>

                  <Button
                    type="submit"
                    variant="primary"
                    size="md"
                    disabled={submitting}
                  >
                    {submitting ? (
                      <>
                        <Loader2
                          className="h-4 w-4 animate-spin"
                          aria-hidden="true"
                        />
                        Queueing Analysis...
                      </>
                    ) : (
                      <>
                        <Play className="h-4 w-4" aria-hidden="true" />
                        Run Change-Impact Analysis
                      </>
                    )}
                  </Button>
                </div>
              </form>
            </GlassCard>
          </motion.div>
        ) : null}

        {/* Live Asynchronous Progress Banner */}
        {isRunning && detail ? (
          <GlassCard className="space-y-2.5 border-cyan-400/30 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="inline-flex items-center gap-2 font-medium text-cyan-200">
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                {liveProgress?.message ||
                  `Running stage: ${detail.current_stage.replaceAll("_", " ")}...`}
              </span>
              <div className="flex items-center gap-3">
                <span className="font-mono text-cyan-300">
                  {liveProgress?.progress_pct ?? detail.progress_pct}%
                </span>
                {canCreate ? (
                  <Button
                    type="button"
                    variant="glass"
                    size="sm"
                    onClick={() => void handleCancel()}
                    className="h-7 border-amber-400/35 text-amber-200"
                  >
                    <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                    Cancel
                  </Button>
                ) : null}
              </div>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-white/10">
              <div
                className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400 transition-all duration-300"
                style={{
                  width: `${Math.max(
                    8,
                    liveProgress?.progress_pct ?? detail.progress_pct
                  )}%`,
                }}
              />
            </div>
          </GlassCard>
        ) : null}

        {/* Main Workspace Layout: History Sidebar + Report Body */}
        {loadingPage ? (
          <GlassCard className="flex items-center gap-2 p-8 text-sm text-slate-400">
            <Loader2
              className="h-4 w-4 animate-spin text-cyan-300"
              aria-hidden="true"
            />
            Loading Change-Impact Analysis workspace...
          </GlassCard>
        ) : (
          <div className="grid gap-6 xl:grid-cols-12">
            {/* Analysis History Sidebar */}
            <div className="space-y-3 xl:col-span-3">
              <GlassCard className="p-4">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="inline-flex items-center gap-2 font-heading text-sm font-semibold text-white">
                    <History className="h-4 w-4 text-violet-300" aria-hidden="true" />
                    Analysis History ({analyses.length})
                  </h2>
                </div>
                {analyses.length === 0 ? (
                  <p className="text-xs text-slate-400">
                    No impact analyses yet. Configure a change set above to run
                    your first analysis.
                  </p>
                ) : (
                  <div className="max-h-[540px] space-y-2 overflow-y-auto pr-1">
                    {analyses.map((a) => {
                      const active = a.id === selectedId;
                      return (
                        <div
                          key={a.id}
                          className={`rounded-xl border p-3 text-xs transition-colors ${
                            active
                              ? "border-cyan-400/45 bg-cyan-500/10"
                              : "border-white/10 bg-white/[0.02] hover:border-white/20"
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <button
                              type="button"
                              onClick={() => setSelectedId(a.id)}
                              className="min-w-0 flex-1 text-left cursor-pointer"
                            >
                              <div className="flex items-center gap-1.5">
                                <Badge
                                  tone={
                                    a.status === "COMPLETED"
                                      ? "emerald"
                                      : a.status === "FAILED"
                                        ? "rose"
                                        : "cyan"
                                  }
                                  className="text-[10px]"
                                >
                                  {a.status}
                                </Badge>
                                <span className="font-mono text-[10px] text-slate-400">
                                  {a.analysis_type.replace("_", " ")}
                                </span>
                              </div>
                              <p className="mt-1.5 font-mono text-[11px] text-slate-200">
                                {a.total_changed_files} files →{" "}
                                {a.total_affected_nodes} affected
                              </p>
                              <p className="mt-0.5 text-[10px] text-slate-500">
                                {new Date(a.created_at).toLocaleString()}
                              </p>
                            </button>
                            {canDelete ? (
                              <button
                                type="button"
                                onClick={() => void handleDelete(a.id)}
                                aria-label="Delete analysis"
                                className="rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300 cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </GlassCard>
            </div>

            {/* Active Report Area */}
            <div className="space-y-5 xl:col-span-9">
              {loadingReport && !detail ? (
                <GlassCard className="flex items-center gap-2 p-8 text-sm text-slate-400">
                  <Loader2
                    className="h-4 w-4 animate-spin text-cyan-300"
                    aria-hidden="true"
                  />
                  Loading impact report...
                </GlassCard>
              ) : !detail ? (
                <GlassCard className="p-10 text-center">
                  <Flame
                    className="mx-auto h-8 w-8 text-violet-300"
                    aria-hidden="true"
                  />
                  <h2 className="mt-3 font-heading text-lg font-semibold text-white">
                    No Change-Impact Report Selected
                  </h2>
                  <p className="mt-1 text-xs text-slate-400">
                    Select changed files, Git revisions, or upload a unified
                    diff to inspect downstream dependencies and regression test
                    candidates.
                  </p>
                </GlassCard>
              ) : (
                <>
                  {/* Failed report banner */}
                  {detail.status === "FAILED" && detail.error_message ? (
                    <div
                      role="alert"
                      className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-4 text-xs text-rose-200"
                    >
                      <AlertCircle
                        className="mt-0.5 h-4 w-4 shrink-0"
                        aria-hidden="true"
                      />
                      <span>
                        <strong>{detail.error_code ?? "ANALYSIS_FAILED"}:</strong>{" "}
                        {detail.error_message}
                      </span>
                    </div>
                  ) : null}

                  {/* Warnings Banner */}
                  {detail.warnings.length > 0 ? (
                    <GlassCard className="border-amber-400/25 bg-amber-500/5 p-3.5 text-xs text-amber-100">
                      <div className="flex items-start gap-2">
                        <AlertTriangle
                          className="mt-0.5 h-4 w-4 shrink-0 text-amber-300"
                          aria-hidden="true"
                        />
                        <ul className="list-disc space-y-0.5 pl-4">
                          {detail.warnings.map((w, i) => (
                            <li key={i}>{w}</li>
                          ))}
                        </ul>
                      </div>
                    </GlassCard>
                  ) : null}

                  {/* Summary Cards */}
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {[
                      {
                        label: "Changed Files / Symbols",
                        value: `${detail.total_changed_files} / ${detail.total_changed_symbols}`,
                        tone: "text-cyan-200",
                      },
                      {
                        label: "Direct / Indirect",
                        value: `${detail.direct_impact_count} / ${detail.indirect_impact_count}`,
                        tone: "text-rose-200",
                      },
                      {
                        label: "Affected Files / Modules",
                        value: `${detail.total_affected_files} / ${detail.total_affected_modules}`,
                        tone: "text-violet-200",
                      },
                      {
                        label: "Tests / APIs / Unresolved",
                        value: `${detail.test_recommendations_count} / ${detail.api_endpoints_count} / ${detail.unresolved_count}`,
                        tone: "text-emerald-200",
                      },
                    ].map((card) => (
                      <GlassCard key={card.label} className="p-3.5">
                        <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                          {card.label}
                        </p>
                        <p
                          className={`mt-1 font-mono text-xl font-medium tabular-nums ${card.tone}`}
                        >
                          {card.value}
                        </p>
                      </GlassCard>
                    ))}
                  </div>

                  {/* Impact Classification Strip */}
                  <GlassCard className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[10px] uppercase text-slate-400">
                        Classification:
                      </span>
                      <Badge tone="rose">
                        Critical: {detail.critical_impact_count}
                      </Badge>
                      <Badge tone="amber">
                        High: {detail.high_impact_count}
                      </Badge>
                      <Badge tone="violet">
                        Medium: {detail.medium_impact_count}
                      </Badge>
                      <Badge tone="cyan">
                        Low: {detail.low_impact_count}
                      </Badge>
                      <Badge tone="neutral">
                        Unresolved: {detail.unresolved_count}
                      </Badge>
                    </div>
                    <span className="font-mono text-[10px] text-slate-500">
                      visited {detail.nodes_visited} nodes ·{" "}
                      {detail.edges_traversed} edges
                    </span>
                  </GlassCard>

                  {/* Deterministic Summary + Optional AI Explanation */}
                  {detail.summary ? (
                    <GlassCard className="space-y-3 p-4">
                      <div className="flex items-center justify-between gap-2">
                        <h2 className="font-heading text-sm font-semibold text-white">
                          Deterministic Impact Summary
                        </h2>
                        <Badge tone="cyan">Static AST + Graph</Badge>
                      </div>
                      <p className="text-xs leading-relaxed text-slate-200">
                        {detail.summary}
                      </p>
                      <p className="text-[11px] text-slate-500">
                        {detail.static_analysis_disclaimer}
                      </p>
                    </GlassCard>
                  ) : null}

                  {detail.ai_explanation ? (
                    <GlassCard className="space-y-2 border-violet-400/25 p-4">
                      <div className="flex items-center justify-between gap-2">
                        <h2 className="inline-flex items-center gap-1.5 font-heading text-sm font-semibold text-white">
                          <Sparkles
                            className="h-4 w-4 text-violet-300"
                            aria-hidden="true"
                          />
                          AI-Assisted Grounded Explanation
                        </h2>
                        <Badge tone="violet">Optional Summary Layer</Badge>
                      </div>
                      <p className="whitespace-pre-wrap text-xs leading-relaxed text-slate-200">
                        {detail.ai_explanation}
                      </p>
                    </GlassCard>
                  ) : null}

                  {/* Interactive Dependency Impact Graph + Evidence Inspector */}
                  {detail.graph_nodes.length > 0 ? (
                    <div className="grid gap-4 lg:grid-cols-12">
                      <div className="space-y-2 lg:col-span-8">
                        <div className="flex items-center justify-between">
                          <h2 className="font-heading text-sm font-semibold text-white">
                            Dependency Propagation Graph
                          </h2>
                          <span className="font-mono text-[10px] text-slate-400">
                            Changed Seed → Direct → Transitive Dependents
                          </span>
                        </div>
                        <ImpactGraphCanvas
                          nodes={detail.graph_nodes}
                          edges={detail.graph_edges}
                          selectedNodeId={selectedNode?.id ?? null}
                          selectedEdgeId={selectedEdge?.id ?? null}
                          onSelectNode={(n) => {
                            setSelectedNode(n);
                            setSelectedEdge(null);
                            const matched = items.find(
                              (it) => it.affected_node_id === n.id
                            );
                            if (matched) setSelectedItem(matched);
                          }}
                          onSelectEdge={(e) => {
                            setSelectedEdge(e);
                            setSelectedNode(null);
                          }}
                        />
                      </div>

                      {/* Evidence & Details Panel */}
                      <GlassCard className="flex flex-col space-y-3 p-4 lg:col-span-4">
                        <h2 className="font-heading text-sm font-semibold text-white">
                          Evidence &amp; Provenance
                        </h2>
                        {selectedEdge ? (
                          <div className="space-y-2 text-xs">
                            <Badge tone="violet">
                              {selectedEdge.relation_type}
                            </Badge>
                            <p className="font-mono text-[11px] text-slate-300">
                              Resolution: {selectedEdge.resolution_method}
                            </p>
                            <p className="font-mono text-[11px] text-cyan-200">
                              Confidence:{" "}
                              {(selectedEdge.confidence * 100).toFixed(0)}%
                            </p>
                            {selectedEdge.source_file_path ? (
                              <p className="font-mono text-[11px] text-slate-400">
                                {selectedEdge.source_file_path}
                                {selectedEdge.source_line
                                  ? `:L${selectedEdge.source_line}`
                                  : ""}
                              </p>
                            ) : null}
                          </div>
                        ) : selectedItem ? (
                          <div className="space-y-3 text-xs">
                            <div>
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge
                                  tone={
                                    IMPACT_LEVEL_TONE[selectedItem.impact_level]
                                  }
                                >
                                  {selectedItem.impact_level}
                                </Badge>
                                <Badge tone="neutral">
                                  {selectedItem.impact_type}
                                </Badge>
                                <span className="font-mono text-[11px] text-cyan-200">
                                  Score {selectedItem.impact_score.toFixed(1)}
                                  /100
                                </span>
                              </div>
                              <p className="mt-2 break-all font-mono text-xs font-semibold text-white">
                                {selectedItem.qualified_name}
                              </p>
                              <p className="mt-0.5 font-mono text-[11px] text-slate-400">
                                {selectedItem.file_path ?? "—"}
                                {selectedItem.start_line
                                  ? `:L${selectedItem.start_line}–L${
                                      selectedItem.end_line ??
                                      selectedItem.start_line
                                    }`
                                  : ""}
                              </p>
                            </div>

                            <p className="leading-relaxed text-slate-300">
                              {selectedItem.explanation}
                            </p>

                            {selectedItem.relationship_path.length > 0 ? (
                              <div className="space-y-1.5">
                                <p className="font-mono text-[10px] uppercase text-slate-400">
                                  Dependency Path (Depth{" "}
                                  {selectedItem.traversal_depth})
                                </p>
                                <div className="space-y-1">
                                  {selectedItem.relationship_path.map(
                                    (hop, idx) => (
                                      <div
                                        key={idx}
                                        className="rounded-lg border border-white/10 bg-white/[0.03] px-2.5 py-1.5 font-mono text-[10px] text-slate-200"
                                      >
                                        {hop.source_name}{" "}
                                        <span className="text-cyan-300">
                                          [{hop.relation_type}]
                                        </span>{" "}
                                        → {hop.target_name}
                                        <span className="ml-1 text-slate-500">
                                          ({hop.resolution_method})
                                        </span>
                                      </div>
                                    )
                                  )}
                                </div>
                              </div>
                            ) : null}

                            {selectedItem.affected_file_id ? (
                              <Link
                                href={`/repos/${repoId}/explorer?fileId=${selectedItem.affected_file_id}${
                                  selectedItem.start_line
                                    ? `&startLine=${selectedItem.start_line}&endLine=${
                                        selectedItem.end_line ??
                                        selectedItem.start_line
                                      }`
                                    : ""
                                }`}
                                className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-400/35 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-100 hover:bg-cyan-500/25"
                              >
                                Inspect Source Code
                                <ExternalLink
                                  className="h-3.5 w-3.5"
                                  aria-hidden="true"
                                />
                              </Link>
                            ) : null}
                          </div>
                        ) : (
                          <p className="text-xs text-slate-400">
                            Select any node, edge, or impacted table row to
                            inspect its verified dependency path and source
                            location.
                          </p>
                        )}
                      </GlassCard>
                    </div>
                  ) : null}

                  {/* Impacted Components Table */}
                  <GlassCard className="space-y-4 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <h2 className="inline-flex items-center gap-2 font-heading text-sm font-semibold text-white">
                        <Layers
                          className="h-4 w-4 text-cyan-300"
                          aria-hidden="true"
                        />
                        Impacted Components ({itemsTotal})
                      </h2>
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="relative">
                          <Search
                            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                            aria-hidden="true"
                          />
                          <Input
                            value={searchText}
                            onChange={(e) => setSearchText(e.target.value)}
                            placeholder="Filter entities..."
                            className="h-8 w-44 pl-8 text-xs"
                          />
                        </div>
                        <select
                          aria-label="Filter by impact level"
                          value={levelFilter}
                          onChange={(e) =>
                            setLevelFilter(e.target.value as ImpactLevel | "")
                          }
                          className="h-8 rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                        >
                          <option value="">All Levels</option>
                          <option value="CRITICAL">Critical</option>
                          <option value="HIGH">High</option>
                          <option value="MEDIUM">Medium</option>
                          <option value="LOW">Low</option>
                          <option value="UNRESOLVED">Unresolved</option>
                        </select>
                        <select
                          aria-label="Filter by impact type"
                          value={typeFilter}
                          onChange={(e) =>
                            setTypeFilter(e.target.value as ImpactType | "")
                          }
                          className="h-8 rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                        >
                          <option value="">Direct &amp; Indirect</option>
                          <option value="direct">Direct Only</option>
                          <option value="indirect">Indirect Only</option>
                          <option value="unresolved">Unresolved</option>
                        </select>
                      </div>
                    </div>

                    {items.length === 0 ? (
                      <p className="py-6 text-center text-xs text-slate-400">
                        No impacted components match the active filters.
                      </p>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-white/10 font-mono text-[10px] uppercase text-slate-400">
                            <tr>
                              <th className="py-2 pr-3">Entity</th>
                              <th className="py-2 pr-3">File</th>
                              <th className="py-2 pr-3">Level</th>
                              <th className="py-2 pr-3">Scope</th>
                              <th className="py-2 pr-3">Score</th>
                              <th className="py-2 pr-3">Conf.</th>
                              <th className="py-2">Explanation</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/5">
                            {items.map((item) => (
                              <tr
                                key={item.id}
                                onClick={() => {
                                  setSelectedItem(item);
                                  setSelectedEdge(null);
                                }}
                                className={`cursor-pointer transition-colors hover:bg-white/[0.04] ${
                                  selectedItem?.id === item.id
                                    ? "bg-cyan-500/10"
                                    : ""
                                }`}
                              >
                                <td className="py-2.5 pr-3 font-mono font-medium text-white">
                                  <div>{item.entity_name}</div>
                                  <div className="text-[10px] text-slate-500">
                                    {item.node_type} · depth{" "}
                                    {item.traversal_depth}
                                  </div>
                                </td>
                                <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-300">
                                  {item.file_path ?? "—"}
                                  {item.start_line ? `:L${item.start_line}` : ""}
                                </td>
                                <td className="py-2.5 pr-3">
                                  <Badge
                                    tone={IMPACT_LEVEL_TONE[item.impact_level]}
                                  >
                                    {item.impact_level}
                                  </Badge>
                                </td>
                                <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-300">
                                  {item.impact_type}
                                </td>
                                <td className="py-2.5 pr-3 font-mono text-cyan-200">
                                  {item.impact_score.toFixed(1)}
                                </td>
                                <td className="py-2.5 pr-3 font-mono text-slate-300">
                                  {(item.confidence * 100).toFixed(0)}%
                                </td>
                                <td className="max-w-xs py-2.5 text-[11px] text-slate-300">
                                  {item.explanation}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </GlassCard>

                  {/* Regression Test Recommendations Panel */}
                  <GlassCard className="space-y-3 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="inline-flex items-center gap-2 font-heading text-sm font-semibold text-white">
                        <FlaskConical
                          className="h-4 w-4 text-emerald-300"
                          aria-hidden="true"
                        />
                        Regression Test Recommendations ({tests.length})
                      </h2>
                      <span className="font-mono text-[10px] text-slate-400">
                        Recommendations only · tests are never executed
                      </span>
                    </div>

                    {tests.length === 0 ? (
                      <p className="rounded-xl border border-white/10 bg-white/[0.02] p-4 text-xs text-slate-400">
                        {testsMessage ||
                          "No directly associated test was identified."}
                      </p>
                    ) : (
                      <div className="grid gap-2.5 md:grid-cols-2">
                        {tests.map((t) => (
                          <div
                            key={t.id}
                            className="rounded-xl border border-white/10 bg-white/[0.02] p-3 text-xs"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <Badge
                                tone={
                                  t.recommendation_type ===
                                  "DIRECT_TEST_CANDIDATE"
                                    ? "emerald"
                                    : "cyan"
                                }
                              >
                                {t.recommendation_type.replaceAll("_", " ")}
                              </Badge>
                              <span className="font-mono text-[10px] text-slate-400">
                                {(t.confidence * 100).toFixed(0)}% conf
                              </span>
                            </div>
                            <p className="mt-2 font-mono font-semibold text-white">
                              {t.test_name || t.test_file_path}
                            </p>
                            <p className="font-mono text-[11px] text-slate-400">
                              {t.test_file_path}
                            </p>
                            <p className="mt-1.5 text-[11px] text-slate-300">
                              {t.reason}
                            </p>
                            {t.test_file_id ? (
                              <Link
                                href={`/repos/${repoId}/explorer?fileId=${t.test_file_id}`}
                                className="mt-2 inline-flex items-center gap-1 text-[11px] text-cyan-300 hover:underline"
                              >
                                Open Test File
                                <ExternalLink
                                  className="h-3 w-3"
                                  aria-hidden="true"
                                />
                              </Link>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    )}
                  </GlassCard>

                  {/* Affected API Endpoints & Public Interfaces (Gracefully hidden when 0) */}
                  {apis.length > 0 ? (
                    <GlassCard className="space-y-3 p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h2 className="inline-flex items-center gap-2 font-heading text-sm font-semibold text-white">
                          <Webhook
                            className="h-4 w-4 text-violet-300"
                            aria-hidden="true"
                          />
                          Affected API Endpoints &amp; Public Interfaces (
                          {apis.length})
                        </h2>
                      </div>
                      <div className="space-y-2">
                        {apis.map((ep) => (
                          <div
                            key={ep.id}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.02] px-3.5 py-2.5 text-xs"
                          >
                            <div className="space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2">
                                {ep.http_method ? (
                                  <Badge tone="violet">{ep.http_method}</Badge>
                                ) : (
                                  <Badge tone="cyan">EXPORT</Badge>
                                )}
                                <span className="font-mono font-semibold text-white">
                                  {ep.route_path || ep.related_symbol}
                                </span>
                                <span className="font-mono text-[10px] text-slate-400">
                                  {ep.interface_change_type.replaceAll(
                                    "_",
                                    " "
                                  )}
                                </span>
                              </div>
                              <p className="font-mono text-[11px] text-slate-400">
                                {ep.source_file_path}
                                {ep.start_line ? `:L${ep.start_line}` : ""}
                              </p>
                            </div>
                            <div className="flex items-center gap-3">
                              <span className="font-mono text-[11px] text-cyan-200">
                                {(ep.confidence * 100).toFixed(0)}% conf
                              </span>
                              {ep.source_file_id ? (
                                <Link
                                  href={`/repos/${repoId}/explorer?fileId=${ep.source_file_id}${
                                    ep.start_line
                                      ? `&startLine=${ep.start_line}&endLine=${
                                          ep.end_line ?? ep.start_line
                                        }`
                                      : ""
                                  }`}
                                  className="inline-flex items-center gap-1 text-[11px] text-cyan-300 hover:underline"
                                >
                                  Source
                                  <ExternalLink
                                    className="h-3 w-3"
                                    aria-hidden="true"
                                  />
                                </Link>
                              ) : null}
                            </div>
                          </div>
                        ))}
                      </div>
                      {apiNote ? (
                        <p className="text-[11px] text-slate-500">{apiNote}</p>
                      ) : null}
                    </GlassCard>
                  ) : null}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}

export default function ImpactAnalysisPage() {
  return (
    <Suspense
      fallback={
        <AppShell>
          <GlassCard className="flex items-center gap-2 p-8 text-sm text-slate-400">
            <Loader2
              className="h-4 w-4 animate-spin text-cyan-300"
              aria-hidden="true"
            />
            Loading Change-Impact Analysis...
          </GlassCard>
        </AppShell>
      }
    >
      <ImpactDashboardContent />
    </Suspense>
  );
}
