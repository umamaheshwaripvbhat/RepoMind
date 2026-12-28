"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  ArrowLeft,
  Ban,
  CheckCircle2,
  Code2,
  Clock,
  FileArchive,
  FileCode2,
  GitBranch,
  Github,
  Loader2,
  MessageSquare,
  Network,
  Play,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { RepoLumenHero } from "@/components/repository/repo-lumen-hero";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  cancelIngestionJob,
  deleteRepository,
  fetchRepositoryDetail,
  fetchRepositoryFiles,
  fetchRepositoryFindings,
  renameRepository,
  retryIngestionJob,
  reviewSecretFinding,
  startRepositoryIndexing,
  startRepositoryParsing,
  subscribeToJobEvents,
} from "@/lib/api";
import {
  TERMINAL_JOB_STATES,
  type JobProgressEvent,
  type RepositoryDetailResponse,
  type RepositoryFileItem,
  type SecretFindingItem,
} from "@/types/repository";

type ActiveTab = "overview" | "files" | "findings";

function RepositoryDetailContent() {
  const params = useParams<{ repoId: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const { workspaces } = useAuth();

  const repoId = params.repoId;
  const initialTab = (searchParams.get("tab") as ActiveTab) || "overview";

  const [tab, setTab] = useState<ActiveTab>(
    ["overview", "files", "findings"].includes(initialTab)
      ? initialTab
      : "overview"
  );
  const [detail, setDetail] = useState<RepositoryDetailResponse | null>(null);
  const [files, setFiles] = useState<RepositoryFileItem[]>([]);
  const [findings, setFindings] = useState<SecretFindingItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [liveEvent, setLiveEvent] = useState<JobProgressEvent | null>(null);

  const [fileSearch, setFileSearch] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");
  const [renameDraft, setRenameDraft] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [fpReasonDrafts, setFpReasonDrafts] = useState<Record<string, string>>(
    {}
  );
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const loadAll = useCallback(
    async (opts?: { silent?: boolean }) => {
      if (!opts?.silent) {
        setLoading(true);
      }
      try {
        const [repoData, fileList, findingList] = await Promise.all([
          fetchRepositoryDetail(repoId),
          fetchRepositoryFiles(repoId),
          fetchRepositoryFindings(repoId),
        ]);
        setDetail(repoData);
        setRenameDraft(repoData.name);
        setFiles(fileList);
        setFindings(findingList);
      } catch (err) {
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Unable to load repository details."
        );
      } finally {
        if (!opts?.silent) {
          setLoading(false);
        }
      }
    },
    [repoId]
  );

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const activeJobId =
    detail?.latest_job && !TERMINAL_JOB_STATES.has(detail.latest_job.state)
      ? detail.latest_job.id
      : null;

  useEffect(() => {
    if (!activeJobId) {
      setLiveEvent(null);
      return;
    }
    return subscribeToJobEvents(activeJobId, {
      onEvent: (event) => setLiveEvent(event),
      onDone: () => void loadAll({ silent: true }),
    });
  }, [activeJobId, loadAll]);

  const workspaceRole = useMemo(() => {
    if (!detail) return "viewer";
    return (
      workspaces.find((w) => w.id === detail.workspace_id)?.role ?? "viewer"
    );
  }, [detail, workspaces]);

  const canModify = workspaceRole === "owner" || workspaceRole === "admin";
  const canDelete = workspaceRole === "owner";
  const canOperateJobs = workspaceRole !== "viewer";

  const filteredFiles = useMemo(() => {
    const q = fileSearch.trim().toLowerCase();
    return files.filter((file) => {
      if (languageFilter && file.language !== languageFilter) return false;
      if (q && !file.file_path.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [files, fileSearch, languageFilter]);

  const languages = useMemo(
    () =>
      Object.entries(detail?.language_stats || {}).sort((a, b) => b[1] - a[1]),
    [detail?.language_stats]
  );

  const handleRename = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || !renameDraft.trim()) return;
    setErrorMessage(null);
    try {
      await renameRepository(detail.id, renameDraft.trim());
      setStatusMessage("Repository renamed.");
      await loadAll({ silent: true });
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to rename repository."
      );
    }
  };

  const handleDelete = async () => {
    if (!detail) return;
    setErrorMessage(null);
    try {
      await deleteRepository(detail.id);
      router.push("/dashboard");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to delete repository."
      );
    }
  };

  const handleToggleFalsePositive = async (finding: SecretFindingItem) => {
    if (!detail) return;
    setErrorMessage(null);
    try {
      const updated = await reviewSecretFinding(detail.id, finding.id, {
        is_false_positive: !finding.is_false_positive,
        false_positive_reason:
          !finding.is_false_positive
            ? fpReasonDrafts[finding.id] || "Reviewed by workspace administrator"
            : undefined,
      });
      setFindings((prev) =>
        prev.map((item) => (item.id === finding.id ? updated : item))
      );
      setStatusMessage(
        updated.is_false_positive
          ? "Marked finding as false positive."
          : "Restored finding as active."
      );
      await loadAll();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to update finding."
      );
    }
  };

  return (
    <AppShell>
      <div className="space-y-6">
        <Link
          href="/dashboard"
          className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-cyan-200"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Repository Dashboard
        </Link>

        {errorMessage ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorMessage}</span>
          </div>
        ) : null}

        {statusMessage ? (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3.5 text-xs text-emerald-200"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{statusMessage}</span>
          </div>
        ) : null}

        {loading || !detail ? (
          <GlassCard className="flex items-center gap-2 p-8 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
            Loading repository intelligence...
          </GlassCard>
        ) : (
          <>
            {/* Precision Architectural Grid & Node Video Hero */}
            <RepoLumenHero
              repoId={detail.id}
              repoName={detail.name}
              branch={detail.branch}
              commitSha={detail.commit_sha}
              statusLabel={(
                liveEvent?.state ??
                detail.latest_job?.state ??
                detail.status
              ).replaceAll("_", " ")}
              sourceType={detail.source_type}
              fileCount={detail.file_count}
              symbolCount={detail.symbol_count}
              chunkCount={detail.chunk_count}
            />

            {/* Repository Controls & Quick Actions Card */}
            <GlassCard className="p-6">
              <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      tone={detail.source_type === "github" ? "violet" : "cyan"}
                    >
                      {detail.source_type === "github" ? (
                        <Github className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <FileArchive className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {detail.source_type.toUpperCase()}
                    </Badge>
                    <Badge
                      tone={
                        detail.status === "ready" ||
                        detail.status === "ready_for_embedding" ||
                        detail.status === "ready_for_parsing"
                          ? "emerald"
                          : detail.status === "failed"
                            ? "rose"
                            : "cyan"
                      }
                    >
                      {(liveEvent?.state ?? detail.latest_job?.state ?? detail.status).replaceAll(
                        "_",
                        " "
                      )}
                    </Badge>
                  </div>
                  <h2 className="font-heading text-lg font-semibold tracking-[-0.015em] text-white">
                    {detail.name} · Pipeline &amp; Tools
                  </h2>
                  <div className="flex flex-wrap items-center gap-4 font-mono text-xs text-slate-400">
                    <span className="inline-flex items-center gap-1">
                      <GitBranch className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                      {detail.branch}
                    </span>
                    {detail.commit_sha ? (
                      <span>commit: {detail.commit_sha.slice(0, 12)}</span>
                    ) : null}
                    <span>{detail.file_count} files</span>
                    <span>{detail.symbol_count} symbols</span>
                    <span>{detail.chunk_count} chunks</span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/chat?repoId=${detail.id}`}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-emerald-400/35 bg-emerald-500/15 px-3.5 text-xs font-medium text-emerald-100 transition-colors hover:bg-emerald-500/25"
                  >
                    <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                    Ask AI Chat
                  </Link>
                  <Link
                    href={`/repos/${detail.id}/search`}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-violet-400/35 bg-violet-500/15 px-3.5 text-xs font-medium text-violet-100 transition-colors hover:bg-violet-500/25"
                  >
                    <Search className="h-3.5 w-3.5" aria-hidden="true" />
                    Search Playground
                  </Link>
                  <Link
                    href={`/repos/${detail.id}/architecture`}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-sky-400/35 bg-sky-500/15 px-3.5 text-xs font-medium text-sky-100 transition-colors hover:bg-sky-500/25"
                  >
                    <Network className="h-3.5 w-3.5" aria-hidden="true" />
                    Architecture Graph
                  </Link>
                  <Link
                    href={`/repos/${detail.id}/impact`}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-rose-400/35 bg-rose-500/15 px-3.5 text-xs font-medium text-rose-100 transition-colors hover:bg-rose-500/25"
                  >
                    <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                    Change Impact
                  </Link>
                  <Link
                    href={`/repos/${detail.id}/explorer`}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-cyan-400/35 bg-cyan-500/15 px-3.5 text-xs font-medium text-cyan-100 transition-colors hover:bg-cyan-500/25"
                  >
                    <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
                    File &amp; Symbol Explorer
                  </Link>
                  {!activeJobId &&
                  detail.current_index_version &&
                  detail.chunk_count > 0 &&
                  canOperateJobs ? (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      disabled={busyAction !== null}
                      onClick={async () => {
                        setErrorMessage(null);
                        setBusyAction("index");
                        try {
                          await startRepositoryIndexing(detail.id);
                          setStatusMessage(
                            "Embedding & BM25S indexing job started."
                          );
                          await loadAll({ silent: true });
                        } catch (err) {
                          setErrorMessage(
                            err instanceof ApiClientError
                              ? err.message
                              : "Unable to start indexing."
                          );
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                    >
                      {busyAction === "index" ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Play className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {busyAction === "index"
                        ? "Starting Index..."
                        : detail.vector_index_version
                          ? "Rebuild Index"
                          : "Build Search Index"}
                    </Button>
                  ) : null}
                  {!activeJobId &&
                  detail.last_ingested_at &&
                  canOperateJobs ? (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      disabled={busyAction !== null}
                      onClick={async () => {
                        setErrorMessage(null);
                        setBusyAction("parse");
                        try {
                          await startRepositoryParsing(detail.id);
                          setStatusMessage("AST parsing & chunking job started.");
                          await loadAll({ silent: true });
                        } catch (err) {
                          setErrorMessage(
                            err instanceof ApiClientError
                              ? err.message
                              : "Unable to start parsing."
                          );
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                    >
                      {busyAction === "parse" ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Play className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {busyAction === "parse"
                        ? "Starting Parse..."
                        : detail.current_index_version
                          ? "Re-parse AST"
                          : "Start Parsing"}
                    </Button>
                  ) : null}
                  {activeJobId && canOperateJobs ? (
                    <Button
                      type="button"
                      variant="glass"
                      size="sm"
                      disabled={busyAction !== null}
                      onClick={async () => {
                        setBusyAction("cancel");
                        try {
                          await cancelIngestionJob(activeJobId);
                          await loadAll({ silent: true });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="border-amber-400/30 text-amber-200"
                    >
                      <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                      Cancel Job
                    </Button>
                  ) : null}
                  {detail.latest_job &&
                  (detail.latest_job.state === "FAILED" ||
                    detail.latest_job.state === "CANCELLED") &&
                  canOperateJobs ? (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      disabled={busyAction !== null}
                      onClick={async () => {
                        if (!detail.latest_job) return;
                        setBusyAction("retry");
                        try {
                          await retryIngestionJob(detail.latest_job.id);
                          await loadAll({ silent: true });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Retry Ingestion
                    </Button>
                  ) : null}
                  {canDelete ? (
                    confirmDelete ? (
                      <div className="flex items-center gap-1.5">
                        <Button
                          type="button"
                          variant="glass"
                          size="sm"
                          onClick={() => void handleDelete()}
                          className="border-rose-400/40 bg-rose-500/20 text-rose-100"
                        >
                          Confirm Delete
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setConfirmDelete(false)}
                        >
                          Cancel
                        </Button>
                      </div>
                    ) : (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setConfirmDelete(true)}
                        className="text-rose-300 hover:bg-rose-500/15"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Delete
                      </Button>
                    )
                  ) : null}
                </div>
              </div>

              {activeJobId ? (
                <div className="mt-5 space-y-2 rounded-xl border border-cyan-400/25 bg-cyan-500/[0.06] p-4">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-cyan-200">
                      {liveEvent?.message ||
                        `Running ${detail.latest_job?.state ?? "ingestion"}...`}
                    </span>
                    <span className="font-mono text-cyan-300">
                      {liveEvent?.progress_pct ?? detail.latest_job?.progress_pct ?? 0}%
                    </span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-white/10">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400 transition-all duration-300"
                      style={{
                        width: `${Math.max(
                          5,
                          liveEvent?.progress_pct ??
                            detail.latest_job?.progress_pct ??
                            0
                        )}%`,
                      }}
                    />
                  </div>
                </div>
              ) : null}
            </GlassCard>

            {/* Tabs */}
            <div
              role="tablist"
              aria-label="Repository inspection views"
              className="flex flex-wrap gap-2 border-b border-white/10 pb-3"
            >
              {(
                [
                  { id: "overview", label: "Overview & Jobs" },
                  { id: "files", label: `File Inventory (${files.length})` },
                  {
                    id: "findings",
                    label: `Secret Scan Findings (${detail.active_findings_count})`,
                  },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === item.id}
                  onClick={() => setTab(item.id)}
                  className={`rounded-xl px-4 py-2 text-xs font-semibold transition-colors cursor-pointer ${
                    tab === item.id
                      ? "bg-gradient-to-r from-violet-500/25 to-cyan-500/20 text-white border border-violet-400/35"
                      : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-200"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            {/* Tab 1: Overview & Jobs */}
            {tab === "overview" ? (
              <div className="grid gap-6 lg:grid-cols-12">
                <GlassCard className="space-y-5 p-6 lg:col-span-5">
                  <h2 className="font-heading text-lg font-semibold text-white">
                    Language &amp; Metadata
                  </h2>
                  {languages.length === 0 ? (
                    <p className="text-xs text-slate-400">
                      Language statistics will appear once inventory completes.
                    </p>
                  ) : (
                    <div className="space-y-2.5">
                      {languages.map(([lang, count]) => {
                        const pct = Math.round(
                          (count / Math.max(1, detail.file_count)) * 100
                        );
                        return (
                          <div key={lang} className="space-y-1">
                            <div className="flex justify-between font-mono text-xs text-slate-300">
                              <span>{lang}</span>
                              <span>
                                {count} ({pct}%)
                              </span>
                            </div>
                            <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                              <div
                                className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400"
                                style={{ width: `${Math.max(4, pct)}%` }}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {canModify ? (
                    <form
                      onSubmit={handleRename}
                      className="space-y-2 border-t border-white/10 pt-4"
                    >
                      <label
                        htmlFor="repo-rename"
                        className="text-xs font-medium text-slate-300"
                      >
                        Rename Repository (ADMIN / OWNER)
                      </label>
                      <div className="flex gap-2">
                        <Input
                          id="repo-rename"
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          className="h-9 text-xs"
                        />
                        <Button type="submit" variant="glass" size="sm">
                          Save
                        </Button>
                      </div>
                    </form>
                  ) : null}
                </GlassCard>

                <GlassCard className="space-y-4 p-6 lg:col-span-7">
                  <div className="flex items-center justify-between">
                    <h2 className="font-heading text-lg font-semibold text-white">
                      Ingestion Job History ({detail.jobs.length})
                    </h2>
                    <Clock className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                  </div>
                  <div className="space-y-2.5">
                    {detail.jobs.map((job) => (
                      <div
                        key={job.id}
                        className="rounded-xl border border-white/10 bg-white/[0.02] p-4 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <Badge
                              tone={
                                job.state === "COMPLETED"
                                  ? "emerald"
                                  : job.state === "FAILED"
                                    ? "rose"
                                    : job.state === "CANCELLED"
                                      ? "amber"
                                      : "cyan"
                              }
                            >
                              {job.state}
                            </Badge>
                            <span className="font-mono text-slate-300">
                              {job.progress_pct}%
                            </span>
                            {job.retry_count > 0 ? (
                              <Badge tone="neutral">
                                Retry #{job.retry_count}
                              </Badge>
                            ) : null}
                          </div>
                          <span className="font-mono text-[11px] text-slate-400">
                            {new Date(job.created_at).toLocaleString()}
                          </span>
                        </div>
                        {job.error_message ? (
                          <p className="mt-2 text-rose-200">{job.error_message}</p>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </GlassCard>
              </div>
            ) : null}

            {/* Tab 2: File Inventory */}
            {tab === "files" ? (
              <GlassCard className="space-y-4 p-6">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <div className="relative w-full sm:max-w-sm">
                    <Search
                      className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
                      aria-hidden="true"
                    />
                    <Input
                      placeholder="Search file paths..."
                      value={fileSearch}
                      onChange={(e) => setFileSearch(e.target.value)}
                      className="h-9 pl-9 text-xs"
                    />
                  </div>
                  <select
                    aria-label="Filter by language"
                    value={languageFilter}
                    onChange={(e) => setLanguageFilter(e.target.value)}
                    className="h-9 rounded-xl border border-white/15 bg-[#070B14] px-3 text-xs text-slate-200"
                  >
                    <option value="">All languages</option>
                    {languages.map(([lang]) => (
                      <option key={lang} value={lang}>
                        {lang}
                      </option>
                    ))}
                  </select>
                </div>

                {filteredFiles.length === 0 ? (
                  <p className="py-6 text-center text-xs text-slate-400">
                    No files match the current filter.
                  </p>
                ) : (
                  <div className="max-h-[480px] divide-y divide-white/10 overflow-y-auto">
                    {filteredFiles.map((file) => (
                      <div
                        key={file.id}
                        className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          <FileCode2
                            className="h-3.5 w-3.5 shrink-0 text-cyan-300/80"
                            aria-hidden="true"
                          />
                          <span className="truncate font-mono text-slate-200">
                            {file.file_path}
                          </span>
                        </div>
                        <div className="flex items-center gap-2">
                          <Badge tone="neutral">{file.language}</Badge>
                          <span className="font-mono text-[11px] text-slate-400">
                            {file.line_count} lines
                          </span>
                          {file.is_excluded ? (
                            <Badge tone="amber">
                              Excluded ({file.exclusion_reason})
                            </Badge>
                          ) : file.secrets_redacted_count > 0 ? (
                            <Badge tone="rose">
                              {file.secrets_redacted_count} redacted
                            </Badge>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </GlassCard>
            ) : null}

            {/* Tab 3: Secret Scan Findings */}
            {tab === "findings" ? (
              <div className="space-y-4">
                <GlassCard className="flex flex-wrap items-center justify-between gap-3 p-5">
                  <div className="flex items-center gap-3">
                    {detail.active_findings_count > 0 ? (
                      <ShieldAlert className="h-6 w-6 text-amber-300" aria-hidden="true" />
                    ) : (
                      <ShieldCheck className="h-6 w-6 text-emerald-300" aria-hidden="true" />
                    )}
                    <div>
                      <h2 className="font-heading text-base font-semibold text-white">
                        Pre-Indexing Secret Scan Report
                      </h2>
                      <p className="text-xs text-slate-400">
                        Plaintext secret values are never stored or sent to
                        models. All flagged secrets are redacted or excluded
                        automatically.
                      </p>
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <Badge
                      tone={detail.active_findings_count > 0 ? "amber" : "emerald"}
                    >
                      {detail.active_findings_count} Active
                    </Badge>
                    <Badge tone="neutral">
                      {detail.false_positive_findings_count} False Positives
                    </Badge>
                  </div>
                </GlassCard>

                {findings.length === 0 ? (
                  <GlassCard className="p-8 text-center text-sm text-slate-400">
                    No secrets or sensitive credential files were detected in
                    this repository.
                  </GlassCard>
                ) : (
                  <div className="space-y-3">
                    {findings.map((finding) => (
                      <GlassCard key={finding.id} className="space-y-3 p-5">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge
                                tone={
                                  finding.is_false_positive
                                    ? "neutral"
                                    : finding.severity === "critical"
                                      ? "rose"
                                      : finding.severity === "high" ||
                                          finding.severity === "medium"
                                        ? "amber"
                                        : "cyan"
                                }
                              >
                                {finding.is_false_positive
                                  ? "IGNORED (FALSE POSITIVE)"
                                  : finding.severity.toUpperCase()}
                              </Badge>
                              <Badge tone="violet">{finding.category}</Badge>
                              <span className="font-mono text-xs text-cyan-200">
                                {finding.rule_id}
                              </span>
                            </div>
                            <p className="font-mono text-xs text-slate-200">
                              {finding.file_path}:{finding.line_number} · action:{" "}
                              <strong>{finding.action_taken}</strong> · scanner:{" "}
                              {finding.scanner}
                            </p>
                          </div>
                          <span className="font-mono text-[11px] text-slate-500">
                            fp: {finding.secret_fingerprint.slice(0, 14)}
                          </span>
                        </div>

                        <pre className="overflow-x-auto rounded-xl border border-white/10 bg-[#070B14] px-3.5 py-2.5 font-mono text-xs text-amber-200">
                          {finding.redacted_preview}
                        </pre>

                        <p className="text-xs leading-relaxed text-slate-300">
                          <strong className="text-cyan-200">Remediation:</strong>{" "}
                          {finding.remediation}
                        </p>

                        {canModify ? (
                          <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-3">
                            {!finding.is_false_positive ? (
                              <Input
                                placeholder="Reason for marking false positive (optional)"
                                value={fpReasonDrafts[finding.id] ?? ""}
                                onChange={(e) =>
                                  setFpReasonDrafts((prev) => ({
                                    ...prev,
                                    [finding.id]: e.target.value,
                                  }))
                                }
                                className="h-8 max-w-sm text-xs"
                              />
                            ) : (
                              <span className="text-xs text-slate-400">
                                Note:{" "}
                                {finding.false_positive_reason ||
                                  "Marked as false positive"}
                              </span>
                            )}
                            <Button
                              type="button"
                              variant="glass"
                              size="sm"
                              onClick={() =>
                                void handleToggleFalsePositive(finding)
                              }
                              className="h-8"
                            >
                              {finding.is_false_positive
                                ? "Restore Active Finding"
                                : "Mark False Positive"}
                            </Button>
                          </div>
                        ) : null}
                      </GlassCard>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
          </>
        )}
      </div>
    </AppShell>
  );
}

export default function RepositoryDetailPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
          Loading repository...
        </div>
      }
    >
      <RepositoryDetailContent />
    </Suspense>
  );
}
