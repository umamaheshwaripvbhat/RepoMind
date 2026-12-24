"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileArchive,
  FolderGit2,
  Github,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import {
  GitHubConnectDialog,
  ZipUploadDialog,
} from "@/components/dashboard/add-repo-dialogs";
import { RepositoryCard } from "@/components/dashboard/repository-card";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  cancelIngestionJob,
  deleteRepository,
  listRepositories,
  renameRepository,
  retryIngestionJob,
  subscribeToJobEvents,
} from "@/lib/api";
import {
  TERMINAL_JOB_STATES,
  type JobProgressEvent,
  type RepositoryCreateResponse,
  type RepositorySummary,
} from "@/types/repository";

const STATUS_FILTERS = [
  { id: "all", label: "All" },
  { id: "ready", label: "Ready" },
  { id: "processing", label: "Processing" },
  { id: "failed", label: "Failed" },
  { id: "cancelled", label: "Cancelled" },
] as const;

export default function DashboardPage() {
  const { activeWorkspace } = useAuth();

  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const [showGitHubDialog, setShowGitHubDialog] = useState(false);
  const [showZipDialog, setShowZipDialog] = useState(false);

  const [liveEvents, setLiveEvents] = useState<Record<string, JobProgressEvent>>(
    {}
  );
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const loadRepos = useCallback(async () => {
    if (!activeWorkspace?.id) {
      setRepos([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const items = await listRepositories(activeWorkspace.id);
      setRepos(items);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load workspace repositories."
      );
    } finally {
      setLoading(false);
    }
  }, [activeWorkspace?.id]);

  useEffect(() => {
    void loadRepos();
  }, [loadRepos]);

  // Subscribe to Redis-backed SSE progress streams for all non-terminal jobs
  const activeJobIdsKey = useMemo(() => {
    return repos
      .map((r) => r.latest_job)
      .filter((job): job is NonNullable<typeof job> => Boolean(job))
      .filter((job) => !TERMINAL_JOB_STATES.has(job.state))
      .map((job) => job.id)
      .sort()
      .join(",");
  }, [repos]);

  useEffect(() => {
    if (!activeJobIdsKey) return;
    const jobIds = activeJobIdsKey.split(",").filter(Boolean);
    const unsubscribers = jobIds.map((jobId) =>
      subscribeToJobEvents(jobId, {
        onEvent: (event) => {
          setLiveEvents((prev) => ({ ...prev, [jobId]: event }));
        },
        onDone: () => {
          void loadRepos();
        },
      })
    );
    return () => {
      for (const unsubscribe of unsubscribers) {
        unsubscribe();
      }
    };
  }, [activeJobIdsKey, loadRepos]);

  const filteredRepos = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return repos.filter((repo) => {
      if (statusFilter !== "all") {
        if (
          statusFilter === "ready" &&
          repo.status !== "ready" &&
          repo.status !== "ready_for_embedding" &&
          repo.status !== "ready_for_parsing"
        ) {
          return false;
        }
        if (
          statusFilter === "processing" &&
          repo.status !== "ingesting" &&
          repo.status !== "queued" &&
          repo.status !== "parsing" &&
          repo.status !== "indexing"
        ) {
          return false;
        }
        if (
          statusFilter !== "ready" &&
          statusFilter !== "processing" &&
          repo.status !== statusFilter
        ) {
          return false;
        }
      }
      if (q && !repo.name.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [repos, searchQuery, statusFilter]);

  const totalFiles = useMemo(
    () => repos.reduce((sum, repo) => sum + repo.file_count, 0),
    [repos]
  );
  const totalFindings = useMemo(
    () => repos.reduce((sum, repo) => sum + repo.secrets_findings_count, 0),
    [repos]
  );

  const canAddRepo = activeWorkspace && activeWorkspace.role !== "viewer";

  const handleCreated = (created: RepositoryCreateResponse) => {
    setShowGitHubDialog(false);
    setShowZipDialog(false);
    setErrorMessage(null);
    setStatusBanner(
      `Queued ingestion for "${created.repository.name}". Live progress updates are streaming below.`
    );
    setRepos((prev) => [created.repository, ...prev]);
  };

  const handleRename = async (repoId: string, name: string) => {
    setErrorMessage(null);
    try {
      const updated = await renameRepository(repoId, name);
      setRepos((prev) => prev.map((r) => (r.id === repoId ? updated : r)));
      setStatusBanner(`Renamed repository to "${updated.name}".`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to rename repository."
      );
    }
  };

  const handleDelete = async (repoId: string) => {
    setErrorMessage(null);
    try {
      await deleteRepository(repoId);
      setRepos((prev) => prev.filter((r) => r.id !== repoId));
      setStatusBanner("Repository and stored files deleted.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to delete repository."
      );
    }
  };

  const handleCancelJob = async (jobId: string) => {
    setErrorMessage(null);
    try {
      await cancelIngestionJob(jobId);
      setStatusBanner("Cancellation requested for ingestion job.");
      await loadRepos();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to cancel job."
      );
    }
  };

  const handleRetryJob = async (jobId: string) => {
    setErrorMessage(null);
    try {
      await retryIngestionJob(jobId);
      setStatusBanner("Retry ingestion job queued.");
      await loadRepos();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to retry job."
      );
    }
  };

  return (
    <AppShell>
      <div className="space-y-6">
        {/* Header & Add Repository Actions */}
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <Badge tone="violet">
              {activeWorkspace?.name ?? "Workspace"} ·{" "}
              {activeWorkspace?.role.toUpperCase() ?? "MEMBER"}
            </Badge>
            <h1 className="mt-3 font-heading text-3xl font-bold text-white">
              Repository Dashboard
            </h1>
            <p className="mt-1 text-sm text-slate-400">
              Connect GitHub repositories or upload ZIP archives for secret
              scanning, inventory, and background ingestion.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="md"
              onClick={() => void loadRepos()}
              disabled={loading}
              aria-label="Refresh repositories"
            >
              <RefreshCw
                className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              Refresh
            </Button>
            {canAddRepo ? (
              <>
                <Button
                  type="button"
                  variant="glass"
                  size="md"
                  onClick={() => setShowZipDialog(true)}
                >
                  <FileArchive className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                  Upload ZIP
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  size="md"
                  onClick={() => setShowGitHubDialog(true)}
                >
                  <Github className="h-4 w-4" aria-hidden="true" />
                  Add GitHub Repo
                </Button>
              </>
            ) : null}
          </div>
        </div>

        {/* Workspace Summary Stats */}
        <div className="grid gap-4 sm:grid-cols-3">
          <GlassCard className="p-4">
            <p className="text-xs uppercase tracking-wider text-slate-400">
              Connected Repositories
            </p>
            <p className="mt-1 font-heading text-2xl font-bold text-white">
              {repos.length}
            </p>
          </GlassCard>
          <GlassCard className="p-4">
            <p className="text-xs uppercase tracking-wider text-slate-400">
              Inventoried Files
            </p>
            <p className="mt-1 font-heading text-2xl font-bold text-cyan-200">
              {totalFiles.toLocaleString()}
            </p>
          </GlassCard>
          <GlassCard className="p-4">
            <p className="text-xs uppercase tracking-wider text-slate-400">
              Secret Scan Findings
            </p>
            <p className="mt-1 flex items-center gap-2 font-heading text-2xl font-bold">
              {totalFindings > 0 ? (
                <>
                  <ShieldAlert className="h-5 w-5 text-amber-300" aria-hidden="true" />
                  <span className="text-amber-200">{totalFindings}</span>
                </>
              ) : (
                <>
                  <ShieldCheck className="h-5 w-5 text-emerald-300" aria-hidden="true" />
                  <span className="text-emerald-200">0</span>
                </>
              )}
            </p>
          </GlassCard>
        </div>

        {/* Feedback Banners */}
        {errorMessage ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorMessage}</span>
          </div>
        ) : null}

        {statusBanner ? (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3.5 text-xs text-emerald-200"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{statusBanner}</span>
          </div>
        ) : null}

        {/* Filter & Search Bar */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative w-full sm:max-w-xs">
            <Search
              className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <Input
              placeholder="Filter repositories..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="h-10 pl-10 text-xs"
              aria-label="Filter repositories"
            />
          </div>

          <div
            role="group"
            aria-label="Filter by repository status"
            className="flex flex-wrap gap-1.5"
          >
            {STATUS_FILTERS.map((filter) => (
              <button
                key={filter.id}
                type="button"
                onClick={() => setStatusFilter(filter.id)}
                className={`rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  statusFilter === filter.id
                    ? "border-cyan-400/40 bg-cyan-500/15 text-cyan-200"
                    : "border-white/10 bg-white/[0.03] text-slate-400 hover:bg-white/[0.06] hover:text-slate-200"
                }`}
              >
                {filter.label}
              </button>
            ))}
          </div>
        </div>

        {/* Repository Grid / Loading / Empty State */}
        {loading ? (
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {[1, 2, 3].map((item) => (
              <GlassCard key={item} className="h-60 animate-pulse p-5">
                <div className="h-5 w-28 rounded bg-white/10" />
                <div className="mt-4 h-6 w-48 rounded bg-white/10" />
                <div className="mt-6 grid grid-cols-2 gap-2">
                  <div className="h-14 rounded-xl bg-white/[0.06]" />
                  <div className="h-14 rounded-xl bg-white/[0.06]" />
                </div>
              </GlassCard>
            ))}
          </div>
        ) : filteredRepos.length === 0 ? (
          <GlassCard className="flex flex-col items-center justify-center px-6 py-16 text-center">
            <span className="flex h-14 w-14 items-center justify-center rounded-2xl border border-violet-400/30 bg-violet-500/15 text-violet-200">
              <FolderGit2 className="h-7 w-7" aria-hidden="true" />
            </span>
            <h2 className="mt-4 font-heading text-xl font-semibold text-white">
              {repos.length === 0
                ? "No repositories in this workspace yet"
                : "No repositories match your current filter"}
            </h2>
            <p className="mt-2 max-w-md text-sm text-slate-400">
              {repos.length === 0
                ? "Connect a public or private GitHub repository or upload a ZIP archive to run secret scanning and build your codebase inventory."
                : "Try clearing the search query or selecting 'All' statuses."}
            </p>
            {repos.length === 0 ? (
              <div className="mt-8 grid w-full max-w-2xl gap-3 text-left sm:grid-cols-4">
                {[
                  {
                    step: "01",
                    title: "Connect Code",
                    desc: "Import from GitHub or upload a ZIP archive.",
                  },
                  {
                    step: "02",
                    title: "Parse & Index",
                    desc: "Tree-sitter AST chunks, pgvector & bm25s.",
                  },
                  {
                    step: "03",
                    title: "Chat & Graph",
                    desc: "Ask cited AI questions & explore dependencies.",
                  },
                  {
                    step: "04",
                    title: "Change Impact",
                    desc: "Trace downstream callers & test candidates.",
                  },
                ].map((item) => (
                  <div
                    key={item.step}
                    className="rounded-xl border border-white/10 bg-white/[0.02] p-3"
                  >
                    <span className="font-mono text-[10px] font-semibold text-cyan-300">
                      STEP {item.step}
                    </span>
                    <p className="mt-1 font-heading text-xs font-semibold text-white">
                      {item.title}
                    </p>
                    <p className="mt-0.5 text-[11px] leading-snug text-slate-400">
                      {item.desc}
                    </p>
                  </div>
                ))}
              </div>
            ) : null}
            {repos.length === 0 && canAddRepo ? (
              <div className="mt-6 flex flex-wrap justify-center gap-3">
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => setShowGitHubDialog(true)}
                >
                  <Github className="h-4 w-4" aria-hidden="true" />
                  Connect GitHub Repo
                </Button>
                <Button
                  type="button"
                  variant="glass"
                  onClick={() => setShowZipDialog(true)}
                >
                  <FileArchive className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                  Upload ZIP Archive
                </Button>
              </div>
            ) : null}
          </GlassCard>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {filteredRepos.map((repo) => (
              <RepositoryCard
                key={repo.id}
                repo={repo}
                liveEvent={
                  repo.latest_job ? liveEvents[repo.latest_job.id] : undefined
                }
                workspaceRole={activeWorkspace?.role ?? "viewer"}
                onRename={handleRename}
                onDelete={handleDelete}
                onCancelJob={handleCancelJob}
                onRetryJob={handleRetryJob}
              />
            ))}
          </div>
        )}
      </div>

      {showGitHubDialog && activeWorkspace ? (
        <GitHubConnectDialog
          workspaceId={activeWorkspace.id}
          onClose={() => setShowGitHubDialog(false)}
          onCreated={handleCreated}
        />
      ) : null}

      {showZipDialog && activeWorkspace ? (
        <ZipUploadDialog
          workspaceId={activeWorkspace.id}
          onClose={() => setShowZipDialog(false)}
          onCreated={handleCreated}
        />
      ) : null}
    </AppShell>
  );
}
