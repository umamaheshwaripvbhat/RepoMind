"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  AlertCircle,
  FileArchive,
  GitBranch,
  Github,
  Loader2,
  ShieldCheck,
  Upload,
  X,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  connectGitHubRepository,
  uploadZipRepository,
} from "@/lib/api";
import type { RepositoryCreateResponse } from "@/types/repository";

interface DialogProps {
  workspaceId: string;
  onClose: () => void;
  onCreated: (created: RepositoryCreateResponse) => void;
}

export function GitHubConnectDialog({
  workspaceId,
  onClose,
  onCreated,
}: DialogProps) {
  const { user } = useAuth();
  const [url, setUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, submitting]);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    if (!url.trim().startsWith("https://github.com/")) {
      setError("Enter a valid HTTPS GitHub URL (https://github.com/owner/repo).");
      return;
    }

    setSubmitting(true);
    try {
      const created = await connectGitHubRepository({
        workspace_id: workspaceId,
        url: url.trim(),
        branch: branch.trim() || undefined,
        name: name.trim() || undefined,
      });
      onCreated(created);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "Unable to connect GitHub repository."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="github-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
    >
      <motion.div
        initial={{ opacity: 0, scale: 0.97, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: 0.16 }}
        className="w-full max-w-lg"
      >
        <GlassCard className="p-6">
          <div className="flex items-start justify-between gap-3 border-b border-white/10 pb-4">
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-violet-400/30 bg-violet-500/15 text-violet-200">
                <Github className="h-5 w-5" aria-hidden="true" />
              </span>
              <div>
                <h2
                  id="github-dialog-title"
                  className="font-heading text-lg font-semibold text-white"
                >
                  Connect GitHub Repository
                </h2>
                <p className="text-xs text-slate-400">
                  Shallow-clones over HTTPS and scans for secrets before parsing.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              aria-label="Close dialog"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] hover:text-white cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            {error ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs text-rose-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{error}</span>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <label
                htmlFor="github-repo-url"
                className="block text-xs font-medium text-slate-300"
              >
                GitHub Repository URL *
              </label>
              <Input
                id="github-repo-url"
                type="url"
                placeholder="https://github.com/owner/repository"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                disabled={submitting}
                required
              />
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor="github-branch"
                  className="flex items-center gap-1.5 text-xs font-medium text-slate-300"
                >
                  <GitBranch className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                  Branch (Optional)
                </label>
                <Input
                  id="github-branch"
                  placeholder="Default branch"
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                  disabled={submitting}
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor="github-name"
                  className="block text-xs font-medium text-slate-300"
                >
                  Display Name (Optional)
                </label>
                <Input
                  id="github-name"
                  placeholder="Defaults to owner/repo"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  disabled={submitting}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.02] px-3.5 py-2.5 text-xs">
              <span className="text-slate-300">
                Private Repo Access:{" "}
                <Badge
                  tone={
                    user?.github_connection_status === "connected"
                      ? "emerald"
                      : user?.github_connection_status === "expired"
                        ? "amber"
                        : "neutral"
                  }
                >
                  {user?.github_connection_status === "connected"
                    ? "GitHub Connected"
                    : user?.github_connection_status === "expired"
                      ? "Token Expired"
                      : "Public Only"}
                </Badge>
              </span>
              <Link
                href="/settings"
                className="text-cyan-300 hover:text-cyan-200"
              >
                Configure in Settings
              </Link>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                onClick={onClose}
                disabled={submitting}
              >
                Cancel
              </Button>
              <Button type="submit" variant="primary" disabled={submitting}>
                {submitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    Validating &amp; Queueing...
                  </>
                ) : (
                  "Connect & Start Ingestion"
                )}
              </Button>
            </div>
          </form>
        </GlassCard>
      </motion.div>
    </div>
  );
}

export function ZipUploadDialog({
  workspaceId,
  onClose,
  onCreated,
}: DialogProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [dragging, setDragging] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, submitting]);

  const handleSelectFile = (file: File | null) => {
    setError(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setError("Only .zip archives are accepted.");
      return;
    }
    if (file.size > 50 * 1024 * 1024) {
      setError("ZIP archive exceeds the 50 MB upload limit.");
      return;
    }
    setSelectedFile(file);
    if (!name.trim()) {
      setName(file.name.replace(/\.zip$/i, ""));
    }
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    if (!selectedFile) {
      setError("Please select a .zip archive to upload.");
      return;
    }

    setSubmitting(true);
    try {
      const created = await uploadZipRepository({
        workspace_id: workspaceId,
        file: selectedFile,
        name: name.trim() || undefined,
      });
      onCreated(created);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to upload ZIP archive."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="zip-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
    >
      <motion.div
        initial={{ opacity: 0, scale: 0.97, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: 0.16 }}
        className="w-full max-w-lg"
      >
        <GlassCard className="p-6">
          <div className="flex items-start justify-between gap-3 border-b border-white/10 pb-4">
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-cyan-400/30 bg-cyan-500/15 text-cyan-200">
                <FileArchive className="h-5 w-5" aria-hidden="true" />
              </span>
              <div>
                <h2
                  id="zip-dialog-title"
                  className="font-heading text-lg font-semibold text-white"
                >
                  Upload ZIP Repository
                </h2>
                <p className="text-xs text-slate-400">
                  Zip-Slip, symlink, and ZIP-bomb protected; code is never executed.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              aria-label="Close dialog"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] hover:text-white cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            {error ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs text-rose-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{error}</span>
              </div>
            ) : null}

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                handleSelectFile(e.dataTransfer.files?.[0] ?? null);
              }}
              onClick={() => fileInputRef.current?.click()}
              className={`flex flex-col items-center justify-center rounded-2xl border border-dashed px-6 py-8 text-center transition-colors cursor-pointer ${
                dragging
                  ? "border-cyan-400 bg-cyan-500/10"
                  : "border-white/20 bg-white/[0.02] hover:border-white/35 hover:bg-white/[0.04]"
              }`}
            >
              <Upload className="h-7 w-7 text-cyan-300" aria-hidden="true" />
              <p className="mt-3 text-sm font-medium text-white">
                {selectedFile
                  ? selectedFile.name
                  : "Drop a .zip archive here, or click to browse"}
              </p>
              <p className="mt-1 text-xs text-slate-400">
                {selectedFile
                  ? `${(selectedFile.size / (1024 * 1024)).toFixed(2)} MB ready for upload`
                  : "Max 50 MB compressed · 250 MB extracted · 5,000 files"}
              </p>
              <input
                ref={fileInputRef}
                type="file"
                accept=".zip,application/zip"
                onChange={(e) => handleSelectFile(e.target.files?.[0] ?? null)}
                className="hidden"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="zip-repo-name"
                className="block text-xs font-medium text-slate-300"
              >
                Repository Display Name (Optional)
              </label>
              <Input
                id="zip-repo-name"
                placeholder="My Local Service"
                value={name}
                onChange={(e) => setName(e.target.value)}
                disabled={submitting}
              />
            </div>

            <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.02] px-3.5 py-2.5 text-[11px] text-slate-400">
              <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-300" aria-hidden="true" />
              <span>
                Files are scanned with Gitleaks &amp; secret detectors before inventory
                completion. Detected secrets are redacted automatically.
              </span>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                onClick={onClose}
                disabled={submitting}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={submitting || !selectedFile}
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    Uploading &amp; Queueing...
                  </>
                ) : (
                  "Upload & Start Ingestion"
                )}
              </Button>
            </div>
          </form>
        </GlassCard>
      </motion.div>
    </div>
  );
}
