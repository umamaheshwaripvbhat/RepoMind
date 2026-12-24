"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  KeyRound,
  Loader2,
  Save,
  Shield,
  Trash2,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiClientError, updateProfile } from "@/lib/api";

export default function SettingsPage() {
  const { user, refreshAuth } = useAuth();

  const [fullName, setFullName] = useState("");
  const [githubPat, setGithubPat] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [clearingPat, setClearingPat] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  useEffect(() => {
    if (user) {
      setFullName(user.full_name);
    }
  }, [user]);

  const handleSave = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorMessage(null);
    setSuccessMessage(null);

    if (fullName.trim().length < 2) {
      setErrorMessage("Full name must be at least 2 characters.");
      return;
    }

    setSavingProfile(true);
    try {
      const payload: { full_name?: string; github_pat?: string } = {
        full_name: fullName.trim(),
      };
      if (githubPat.trim().length > 0) {
        payload.github_pat = githubPat.trim();
      }
      await updateProfile(payload);
      await refreshAuth();
      setGithubPat("");
      setSuccessMessage("Account settings updated.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to save settings."
      );
    } finally {
      setSavingProfile(false);
    }
  };

  const handleClearPat = async () => {
    setErrorMessage(null);
    setSuccessMessage(null);
    setClearingPat(true);
    try {
      await updateProfile({ github_pat: "" });
      await refreshAuth();
      setSuccessMessage("Encrypted GitHub PAT removed from your account.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to clear token."
      );
    } finally {
      setClearingPat(false);
    }
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-3xl space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <Badge tone="violet">Account Settings</Badge>
            <h1 className="mt-3 font-heading text-3xl font-bold text-white">
              Profile &amp; Developer Credentials
            </h1>
            <p className="mt-1 text-sm text-slate-400">
              Manage your RepoMind profile and optional encrypted GitHub PAT for
              private repositories.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/settings/ai"
              className="inline-flex h-10 items-center gap-2 rounded-xl border border-violet-400/30 bg-violet-500/15 px-4 text-xs font-medium text-violet-100 hover:bg-violet-500/25"
            >
              <Cpu className="h-4 w-4 text-violet-300" aria-hidden="true" />
              LLM Providers
            </Link>
            <Link
              href="/settings/security"
              className="inline-flex h-10 items-center gap-2 rounded-xl border border-white/15 bg-white/[0.04] px-4 text-xs font-medium text-slate-200 hover:bg-white/[0.08]"
            >
              <Shield className="h-4 w-4 text-cyan-300" aria-hidden="true" />
              Security &amp; Sessions
            </Link>
          </div>
        </div>

        <GlassCard className="p-6 sm:p-8">
          <form onSubmit={handleSave} className="space-y-5">
            {errorMessage ? (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs text-rose-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{errorMessage}</span>
              </div>
            ) : null}

            {successMessage ? (
              <div
                role="status"
                className="flex items-start gap-2.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3.5 text-xs text-emerald-200"
              >
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{successMessage}</span>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <label
                htmlFor="settings-email"
                className="block text-xs font-medium text-slate-300"
              >
                Email Address
              </label>
              <Input
                id="settings-email"
                value={user?.email ?? ""}
                disabled
                readOnly
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="settings-name"
                className="block text-xs font-medium text-slate-300"
              >
                Full Name
              </label>
              <Input
                id="settings-name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                disabled={savingProfile}
                required
              />
            </div>

            <div className="space-y-2 border-t border-white/10 pt-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label
                  htmlFor="settings-pat"
                  className="flex items-center gap-1.5 text-xs font-medium text-slate-300"
                >
                  <KeyRound className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                  GitHub Connection (Personal Access Token)
                </label>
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
                    ? "Connected"
                    : user?.github_connection_status === "expired"
                      ? "Expired — Reconnect"
                      : "Not Connected"}
                </Badge>
              </div>
              <Input
                id="settings-pat"
                type="password"
                placeholder={
                  user?.github_connection_status === "connected"
                    ? "Enter a new token to rotate your GitHub connection"
                    : user?.github_connection_status === "expired"
                      ? "Your previous credential expired — enter a fresh token"
                      : "ghp_... (encrypted at rest; never exposed to frontend or LLM)"
                }
                value={githubPat}
                onChange={(e) => setGithubPat(e.target.value)}
                disabled={savingProfile}
              />
              <p className="text-[11px] leading-relaxed text-slate-400">
                Credentials are encrypted with Fernet authenticated encryption
                on the backend and are never returned by any API endpoint.
              </p>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
              {user && user.github_connection_status !== "not_connected" ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => void handleClearPat()}
                  disabled={clearingPat}
                  className="text-rose-300 hover:bg-rose-500/15 hover:text-rose-200"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  {clearingPat ? "Disconnecting..." : "Disconnect GitHub"}
                </Button>
              ) : (
                <span />
              )}

              <Button
                type="submit"
                variant="primary"
                disabled={savingProfile}
              >
                {savingProfile ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    Saving...
                  </>
                ) : (
                  <>
                    <Save className="h-4 w-4" aria-hidden="true" />
                    Save Changes
                  </>
                )}
              </Button>
            </div>
          </form>
        </GlassCard>
      </div>
    </AppShell>
  );
}
