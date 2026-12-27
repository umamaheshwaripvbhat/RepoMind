"use client";

import { useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  Ban,
  Check,
  FileArchive,
  FileCode2,
  GitBranch,
  Github,
  Loader2,
  Pencil,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  TERMINAL_JOB_STATES,
  type JobProgressEvent,
  type JobState,
  type RepositorySummary,
} from "@/types/repository";
import type { WorkspaceRole } from "@/types/auth";

function jobStateBadgeTone(
  state: JobState | undefined
): "emerald" | "cyan" | "violet" | "amber" | "rose" | "neutral" {
  switch (state) {
    case "COMPLETED":
      return "emerald";
    case "SCANNING":
    case "PARSING":
    case "CHUNKING":
    case "EMBEDDING":
    case "BM25_INDEXING":
      return "cyan";
    case "FETCHING":
    case "EXTRACTING":
    case "QUEUED":
      return "violet";
    case "CANCELLED":
      return "amber";
    case "FAILED":
      return "rose";
    default:
      return "neutral";
  }
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

interface RepositoryCardProps {
  repo: RepositorySummary;
  liveEvent?: JobProgressEvent;
  workspaceRole: WorkspaceRole;
  onRename: (repoId: string, name: string) => Promise<void>;
  onDelete: (repoId: string) => Promise<void>;
  onCancelJob: (jobId: string) => Promise<void>;
  onRetryJob: (jobId: string) => Promise<void>;
}

export function RepositoryCard({
  repo,
  liveEvent,
  workspaceRole,
  onRename,
  onDelete,
  onCancelJob,
  onRetryJob,
}: RepositoryCardProps) {
  const [editingName, setEditingName] = useState(false);
  const [draftName, setDraftName] = useState(repo.name);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const activeState: JobState =
    liveEvent?.state ?? repo.latest_job?.state ?? "QUEUED";
  const progressPct =
    liveEvent?.progress_pct ?? repo.latest_job?.progress_pct ?? 0;
  const errorMessage =
    liveEvent?.error_message ?? repo.latest_job?.error_message ?? null;
  const isRunning = !TERMINAL_JOB_STATES.has(activeState);
  const canRetry = activeState === "FAILED" || activeState === "CANCELLED";

  const canModify = workspaceRole === "owner" || workspaceRole === "admin";
  const canOperateJobs = workspaceRole !== "viewer";
  const canDelete = workspaceRole === "owner";

  const topLanguages = Object.entries(repo.language_stats || {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, 4);

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftName.trim() || draftName.trim() === repo.name) {
      setEditingName(false);
      return;
    }
    setBusyAction("rename");
    try {
      await onRename(repo.id, draftName.trim());
      setEditingName(false);
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteConfirm = async () => {
    setBusyAction("delete");
    try {
      await onDelete(repo.id);
    } finally {
      setBusyAction(null);
      setConfirmDelete(false);
    }
  };

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.18 }}
    >
      <GlassCard className="flex h-full flex-col justify-between gap-4 p-5 transition-colors hover:border-white/20">
        <div className="space-y-4">
          {/* Header */}
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={repo.source_type === "github" ? "violet" : "cyan"}>
                  {repo.source_type === "github" ? (
                    <Github className="h-3 w-3" aria-hidden="true" />
                  ) : (
                    <FileArchive className="h-3 w-3" aria-hidden="true" />
                  )}
                  {repo.source_type === "github" ? "GitHub" : "ZIP"}
                </Badge>
                <Badge tone={jobStateBadgeTone(activeState)}>
                  {isRunning ? (
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : null}
                  {activeState.replaceAll("_", " ")}
                </Badge>
              </div>

              {editingName ? (
                <form
                  onSubmit={handleRenameSubmit}
                  className="mt-2.5 flex items-center gap-1.5"
                >
                  <Input
                    value={draftName}
                    onChange={(e) => setDraftName(e.target.value)}
                    disabled={busyAction === "rename"}
                    className="h-8 text-xs"
                    aria-label="Repository name"
                  />
                  <Button
                    type="submit"
                    variant="glass"
                    size="sm"
                    disabled={busyAction === "rename"}
                    className="h-8 px-2"
                    aria-label="Save name"
                  >
                    <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setDraftName(repo.name);
                      setEditingName(false);
                    }}
                    className="h-8 px-2"
                    aria-label="Cancel rename"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </form>
              ) : (
                <div className="mt-2 flex items-center gap-1.5">
                  <Link
                    href={`/repos/${repo.id}`}
                    className="truncate font-heading text-[16px] font-semibold tracking-[-0.015em] text-white hover:text-cyan-200"
                  >
                    {repo.name}
                  </Link>
                  {canModify ? (
                    <button
                      type="button"
                      onClick={() => {
                        setDraftName(repo.name);
                        setEditingName(true);
                      }}
                      aria-label={`Rename ${repo.name}`}
                      className="rounded p-1 text-slate-400 hover:bg-white/[0.06] hover:text-slate-200 cursor-pointer"
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              )}

              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-slate-400">
                <span className="inline-flex items-center gap-1">
                  <GitBranch className="h-3 w-3 text-cyan-300/70" aria-hidden="true" />
                  {repo.branch}
                </span>
                {repo.commit_sha ? (
                  <span>sha: {repo.commit_sha.slice(0, 8)}</span>
                ) : null}
              </div>
            </div>
          </div>

          {/* Live Progress Bar */}
          {isRunning ? (
            <div className="space-y-1.5 rounded-xl border border-cyan-400/20 bg-cyan-500/[0.06] p-3">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-cyan-200">
                  {liveEvent?.message || `Stage: ${activeState.replaceAll("_", " ")}`}
                </span>
                <span className="font-mono text-cyan-300">{progressPct}%</span>
              </div>
              <div
                role="progressbar"
                aria-valuenow={progressPct}
                aria-valuemin={0}
                aria-valuemax={100}
                className="h-2 overflow-hidden rounded-full bg-white/10"
              >
                <div
                  className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400 transition-all duration-300"
                  style={{ width: `${Math.max(5, progressPct)}%` }}
                />
              </div>
              {liveEvent && liveEvent.files_discovered > 0 ? (
                <p className="font-mono text-[11px] text-slate-400">
                  Scanned {liveEvent.files_scanned}/{liveEvent.files_discovered} files
                </p>
              ) : null}
            </div>
          ) : null}

          {/* Failure Banner */}
          {activeState === "FAILED" && errorMessage ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs leading-relaxed text-rose-200"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="break-words">{errorMessage}</span>
            </div>
          ) : null}

          {/* Inventory & Secret Scan Stats */}
          <div className="grid grid-cols-2 gap-2.5">
            <div className="rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2.5">
              <p className="text-[11px] text-slate-400">Inventory</p>
              <p className="mt-0.5 flex items-center gap-1.5 font-mono text-xs font-medium text-slate-100">
                <FileCode2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                {repo.file_count} files · {formatBytes(repo.total_size_bytes)}
              </p>
            </div>
            <Link
              href={`/repos/${repo.id}?tab=findings`}
              className="rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2.5 transition-colors hover:border-white/20 hover:bg-white/[0.05]"
            >
              <p className="text-[11px] text-slate-400">Secret Scan</p>
              <p className="mt-0.5 flex items-center gap-1.5 font-mono text-xs font-medium">
                {repo.secrets_findings_count > 0 ? (
                  <>
                    <ShieldAlert className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
                    <span className="text-amber-200">
                      {repo.secrets_findings_count} finding
                      {repo.secrets_findings_count === 1 ? "" : "s"} (redacted)
                    </span>
                  </>
                ) : (
                  <>
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                    <span className="text-emerald-200">Clean scan</span>
                  </>
                )}
              </p>
            </Link>
          </div>

          {/* Language Pills */}
          {topLanguages.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {topLanguages.map(([lang, count]) => (
                <span
                  key={lang}
                  className="rounded-lg border border-white/10 bg-white/[0.03] px-2 py-0.5 font-mono text-[11px] text-slate-300"
                >
                  {lang}: {count}
                </span>
              ))}
            </div>
          ) : null}
        </div>

        {/* Action Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-3.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {isRunning && canOperateJobs && repo.latest_job ? (
              <Button
                type="button"
                variant="glass"
                size="sm"
                disabled={busyAction === "cancel"}
                onClick={async () => {
                  if (!repo.latest_job) return;
                  setBusyAction("cancel");
                  try {
                    await onCancelJob(repo.latest_job.id);
                  } finally {
                    setBusyAction(null);
                  }
                }}
                className="h-8 border-amber-400/30 text-amber-200 hover:bg-amber-500/15"
              >
                <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                {busyAction === "cancel" ? "Cancelling..." : "Cancel"}
              </Button>
            ) : null}

            {canRetry && canOperateJobs && repo.latest_job ? (
              <Button
                type="button"
                variant="glass"
                size="sm"
                disabled={busyAction === "retry"}
                onClick={async () => {
                  if (!repo.latest_job) return;
                  setBusyAction("retry");
                  try {
                    await onRetryJob(repo.latest_job.id);
                  } finally {
                    setBusyAction(null);
                  }
                }}
                className="h-8 border-cyan-400/30 text-cyan-200 hover:bg-cyan-500/15"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {busyAction === "retry" ? "Retrying..." : "Retry"}
              </Button>
            ) : null}

            {canDelete ? (
              confirmDelete ? (
                <div className="flex items-center gap-1">
                  <Button
                    type="button"
                    variant="glass"
                    size="sm"
                    disabled={busyAction === "delete"}
                    onClick={() => void handleDeleteConfirm()}
                    className="h-8 border-rose-400/40 bg-rose-500/20 text-rose-100 hover:bg-rose-500/30"
                  >
                    {busyAction === "delete" ? "Deleting..." : "Confirm"}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmDelete(false)}
                    className="h-8 px-2"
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
                  aria-label={`Delete ${repo.name}`}
                  className="h-8 px-2 text-rose-300 hover:bg-rose-500/15 hover:text-rose-200"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              )
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Link
              href={`/chat?repoId=${repo.id}`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-emerald-400/30 bg-emerald-500/15 px-2.5 text-xs font-medium text-emerald-100 transition-colors hover:bg-emerald-500/25"
            >
              Chat
            </Link>
            <Link
              href={`/repos/${repo.id}/search`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-cyan-400/30 bg-cyan-500/15 px-2.5 text-xs font-medium text-cyan-100 transition-colors hover:bg-cyan-500/25"
            >
              Search
            </Link>
            <Link
              href={`/repos/${repo.id}/architecture`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-sky-400/30 bg-sky-500/15 px-2.5 text-xs font-medium text-sky-100 transition-colors hover:bg-sky-500/25"
            >
              Graph
            </Link>
            <Link
              href={`/repos/${repo.id}/impact`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-rose-400/30 bg-rose-500/15 px-2.5 text-xs font-medium text-rose-100 transition-colors hover:bg-rose-500/25"
            >
              Impact
            </Link>
            <Link
              href={`/repos/${repo.id}/explorer`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-violet-400/30 bg-violet-500/15 px-2.5 text-xs font-medium text-violet-100 transition-colors hover:bg-violet-500/25"
            >
              Explorer
            </Link>
            <Link
              href={`/repos/${repo.id}`}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-white/15 bg-white/[0.04] px-2.5 text-xs font-medium text-slate-200 transition-colors hover:border-cyan-400/35 hover:bg-cyan-500/10"
            >
              Inspect
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </GlassCard>
    </motion.div>
  );
}
