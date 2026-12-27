"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  KeyRound,
  Loader2,
  LogOut,
  Monitor,
  ShieldAlert,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  changePassword,
  fetchAuditEvents,
  fetchSessions,
} from "@/lib/api";
import type { AuditEventItem, RefreshSessionItem } from "@/types/auth";

export default function SecuritySettingsPage() {
  const { logout, logoutAll, refreshAuth } = useAuth();

  const [sessions, setSessions] = useState<RefreshSessionItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEventItem[]>([]);
  const [loadingData, setLoadingData] = useState(true);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmNewPassword, setConfirmNewPassword] = useState("");
  const [updatingPassword, setUpdatingPassword] = useState(false);

  const [signingOut, setSigningOut] = useState(false);
  const [signingOutAll, setSigningOutAll] = useState(false);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const loadSecurityData = useCallback(async () => {
    setLoadingData(true);
    try {
      const [sessionList, eventList] = await Promise.all([
        fetchSessions(),
        fetchAuditEvents(),
      ]);
      setSessions(sessionList);
      setAuditEvents(eventList);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load active sessions and audit log."
      );
    } finally {
      setLoadingData(false);
    }
  }, []);

  useEffect(() => {
    void loadSecurityData();
  }, [loadSecurityData]);

  const handlePasswordChange = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    setErrorMessage(null);
    setSuccessMessage(null);

    if (newPassword !== confirmNewPassword) {
      setErrorMessage("New passwords do not match.");
      return;
    }

    setUpdatingPassword(true);
    try {
      const res = await changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        confirm_new_password: confirmNewPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      setSuccessMessage(res.message);
      await refreshAuth();
      await loadSecurityData();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Failed to change password."
      );
    } finally {
      setUpdatingPassword(false);
    }
  };

  const handleLogoutCurrent = async () => {
    setSigningOut(true);
    await logout();
  };

  const handleLogoutAll = async () => {
    setSigningOutAll(true);
    await logoutAll();
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-4xl space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <Link
              href="/settings"
              className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-cyan-200"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Back to Account Settings
            </Link>
            <h1 className="mt-2 font-heading text-2xl font-semibold tracking-[-0.02em] text-white sm:text-[28px]">
              Security, Sessions &amp; Audit Log
            </h1>
            <p className="mt-1 text-sm text-slate-400">
              Rotating HttpOnly refresh sessions with reuse detection, Argon2id
              password updates, and authentication audit history.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="glass"
              size="sm"
              onClick={() => void handleLogoutCurrent()}
              disabled={signingOut || signingOutAll}
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              {signingOut ? "Signing out..." : "Sign Out Current"}
            </Button>
            <Button
              type="button"
              variant="glass"
              size="sm"
              onClick={() => void handleLogoutAll()}
              disabled={signingOut || signingOutAll}
              className="border-rose-400/30 text-rose-200 hover:bg-rose-500/20"
            >
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              {signingOutAll ? "Revoking all..." : "Sign Out All Sessions"}
            </Button>
          </div>
        </div>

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

        <div className="grid gap-6 lg:grid-cols-12">
          {/* Change Password */}
          <GlassCard className="p-6 lg:col-span-5">
            <div className="flex items-center gap-2 text-white">
              <KeyRound className="h-4 w-4 text-cyan-300" aria-hidden="true" />
              <h2 className="font-heading text-base font-semibold">
                Change Password
              </h2>
            </div>
            <p className="mt-1 text-xs text-slate-400">
              Updating your password revokes all other active sessions.
            </p>
            <form onSubmit={handlePasswordChange} className="mt-4 space-y-3">
              <div className="space-y-1">
                <label
                  htmlFor="current-password"
                  className="text-xs text-slate-300"
                >
                  Current Password
                </label>
                <Input
                  id="current-password"
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  disabled={updatingPassword}
                  required
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="new-password" className="text-xs text-slate-300">
                  New Password
                </label>
                <Input
                  id="new-password"
                  type="password"
                  placeholder="10+ chars, upper, lower, number, symbol"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  disabled={updatingPassword}
                  required
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor="confirm-new-password"
                  className="text-xs text-slate-300"
                >
                  Confirm New Password
                </label>
                <Input
                  id="confirm-new-password"
                  type="password"
                  value={confirmNewPassword}
                  onChange={(e) => setConfirmNewPassword(e.target.value)}
                  disabled={updatingPassword}
                  required
                />
              </div>
              <Button
                type="submit"
                variant="primary"
                disabled={updatingPassword}
                className="w-full"
              >
                {updatingPassword ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    Updating...
                  </>
                ) : (
                  "Update Password"
                )}
              </Button>
            </form>
          </GlassCard>

          {/* Active Sessions */}
          <GlassCard className="p-6 lg:col-span-7">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-white">
                <Monitor className="h-4 w-4 text-violet-300" aria-hidden="true" />
                <h2 className="font-heading text-base font-semibold">
                  Active Refresh Sessions ({sessions.length})
                </h2>
              </div>
              <Badge tone="cyan">Hashed in DB</Badge>
            </div>
            <div className="mt-4 space-y-2.5">
              {loadingData ? (
                <p className="text-xs text-slate-400">Loading sessions...</p>
              ) : sessions.length === 0 ? (
                <p className="text-xs text-slate-400">
                  No active sessions found.
                </p>
              ) : (
                sessions.map((session) => (
                  <div
                    key={session.id}
                    className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        {session.is_current ? (
                          <Badge tone="emerald">Current Session</Badge>
                        ) : (
                          <Badge tone="neutral">Other Device</Badge>
                        )}
                        {session.remember_me ? (
                          <Badge tone="violet">Remembered (14d)</Badge>
                        ) : null}
                      </div>
                      <span className="font-mono text-[11px] text-slate-400">
                        IP: {session.ip_address ?? "unknown"}
                      </span>
                    </div>
                    <p className="mt-2 truncate text-xs text-slate-300">
                      {session.user_agent || "Browser session"}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                      Expires {new Date(session.expires_at).toLocaleString()}
                    </p>
                  </div>
                ))
              )}
            </div>
          </GlassCard>
        </div>

        {/* Authentication Audit Events */}
        <GlassCard className="p-6">
          <div className="flex items-center gap-2 text-white">
            <Activity className="h-4 w-4 text-cyan-300" aria-hidden="true" />
            <h2 className="font-heading text-base font-semibold">
              Recent Authentication Audit Log
            </h2>
          </div>
          <div className="mt-4 divide-y divide-white/10">
            {loadingData ? (
              <p className="py-3 text-xs text-slate-400">Loading audit events...</p>
            ) : auditEvents.length === 0 ? (
              <p className="py-3 text-xs text-slate-400">No events recorded yet.</p>
            ) : (
              auditEvents.map((event) => (
                <div
                  key={event.id}
                  className="flex flex-wrap items-center justify-between gap-2 py-3 text-xs"
                >
                  <div className="flex items-center gap-2.5">
                    <Badge
                      tone={
                        event.event_type.includes("failed") ||
                        event.event_type.includes("reuse")
                          ? "rose"
                          : event.event_type.includes("logout")
                            ? "amber"
                            : "cyan"
                      }
                    >
                      {event.event_type}
                    </Badge>
                    <span className="font-mono text-slate-400">
                      {event.ip_address ?? "unknown"}
                    </span>
                  </div>
                  <span className="text-slate-400">
                    {new Date(event.created_at).toLocaleString()}
                  </span>
                </div>
              ))
            )}
          </div>
        </GlassCard>
      </div>
    </AppShell>
  );
}
