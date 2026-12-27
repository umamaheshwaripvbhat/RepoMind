"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Building2,
  Check,
  CheckCircle2,
  Loader2,
  Pencil,
  Plus,
  Trash2,
  UserPlus,
  Users,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { WorkspaceHlsHero } from "@/components/workspaces/workspace-hls-hero";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  createWorkspace,
  deleteWorkspace,
  fetchWorkspaceDetail,
  inviteWorkspaceMember,
  removeWorkspaceMember,
  renameWorkspace,
  updateWorkspaceMemberRole,
} from "@/lib/api";
import type { WorkspaceDetail, WorkspaceRole } from "@/types/auth";

const ROLE_OPTIONS: WorkspaceRole[] = ["owner", "admin", "member", "viewer"];

export default function WorkspacesPage() {
  const { user, workspaces, activeWorkspace, selectWorkspace, refreshAuth } =
    useAuth();

  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const createInputRef = useRef<HTMLInputElement | null>(null);

  const [detail, setDetail] = useState<WorkspaceDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [renameValue, setRenameValue] = useState("");
  const [renaming, setRenaming] = useState(false);

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<WorkspaceRole>("member");
  const [inviting, setInviting] = useState(false);

  const [deleting, setDeleting] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const loadWorkspaceDetail = useCallback(async (workspaceId: string) => {
    setLoadingDetail(true);
    try {
      const data = await fetchWorkspaceDetail(workspaceId);
      setDetail(data);
      setRenameValue(data.name);
      setConfirmDelete(false);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load workspace details."
      );
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    if (activeWorkspace?.id) {
      void loadWorkspaceDetail(activeWorkspace.id);
    } else {
      setDetail(null);
    }
  }, [activeWorkspace?.id, loadWorkspaceDetail]);

  const clearFeedback = () => {
    setErrorMessage(null);
    setStatusMessage(null);
  };

  const handleCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    clearFeedback();
    if (newName.trim().length < 2) {
      setErrorMessage("Workspace name must be at least 2 characters.");
      return;
    }
    setCreating(true);
    try {
      const created = await createWorkspace(newName.trim());
      setNewName("");
      await refreshAuth();
      selectWorkspace(created.id);
      setStatusMessage(`Created workspace "${created.name}".`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to create workspace."
      );
    } finally {
      setCreating(false);
    }
  };

  const handleRename = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!detail) return;
    clearFeedback();
    setRenaming(true);
    try {
      const updated = await renameWorkspace(detail.id, renameValue.trim());
      await refreshAuth();
      await loadWorkspaceDetail(updated.id);
      setStatusMessage(`Renamed workspace to "${updated.name}".`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to rename workspace."
      );
    } finally {
      setRenaming(false);
    }
  };

  const handleDelete = async () => {
    if (!detail) return;
    clearFeedback();
    setDeleting(true);
    try {
      await deleteWorkspace(detail.id);
      await refreshAuth();
      setStatusMessage(`Deleted workspace "${detail.name}".`);
      setConfirmDelete(false);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to delete workspace."
      );
    } finally {
      setDeleting(false);
    }
  };

  const handleInvite = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!detail) return;
    clearFeedback();
    if (!inviteEmail.includes("@")) {
      setErrorMessage("Please enter a valid registered user email.");
      return;
    }
    setInviting(true);
    try {
      const added = await inviteWorkspaceMember(detail.id, {
        email: inviteEmail.trim(),
        role: inviteRole,
      });
      setInviteEmail("");
      await refreshAuth();
      await loadWorkspaceDetail(detail.id);
      setStatusMessage(`Added ${added.email} as ${added.role.toUpperCase()}.`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to add member."
      );
    } finally {
      setInviting(false);
    }
  };

  const handleRoleChange = async (
    memberUserId: string,
    role: WorkspaceRole
  ) => {
    if (!detail) return;
    clearFeedback();
    try {
      await updateWorkspaceMemberRole(detail.id, memberUserId, role);
      await refreshAuth();
      await loadWorkspaceDetail(detail.id);
      setStatusMessage("Updated workspace member role.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to update role."
      );
    }
  };

  const handleRemoveMember = async (memberUserId: string, email: string) => {
    if (!detail) return;
    clearFeedback();
    try {
      await removeWorkspaceMember(detail.id, memberUserId);
      await refreshAuth();
      await loadWorkspaceDetail(detail.id);
      setStatusMessage(`Removed ${email} from workspace.`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError ? err.message : "Failed to remove member."
      );
    }
  };

  const canManageWorkspace =
    detail?.role === "owner" || detail?.role === "admin";
  const isOwner = detail?.role === "owner";

  return (
    <AppShell>
      <div className="space-y-6">
        <WorkspaceHlsHero
          activeWorkspaceName={activeWorkspace?.name ?? "Personal Workspace"}
          activeWorkspaceRole={activeWorkspace?.role ?? "member"}
          workspaceCount={workspaces.length}
          memberCount={detail?.members.length ?? activeWorkspace?.member_count ?? 1}
          onFocusCreate={() => {
            createInputRef.current?.scrollIntoView({
              behavior: "smooth",
              block: "center",
            });
            createInputRef.current?.focus();
          }}
        />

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

        <div className="grid gap-6 lg:grid-cols-12">
          {/* Left Column: Workspace List + Create Form */}
          <div id="create-workspace" className="scroll-mt-24 space-y-6 lg:col-span-5">
            <GlassCard className="p-5">
              <h2 className="font-heading text-base font-semibold text-white">
                Create Workspace
              </h2>
              <p className="mt-1 text-xs text-slate-400">
                You are automatically assigned the OWNER role on new workspaces.
              </p>
              <form onSubmit={handleCreate} className="mt-4 flex gap-2">
                <Input
                  ref={createInputRef}
                  placeholder="Platform Engineering"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  disabled={creating}
                  aria-label="New workspace name"
                />
                <Button
                  type="submit"
                  variant="primary"
                  disabled={creating}
                  className="shrink-0"
                >
                  {creating ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Plus className="h-4 w-4" aria-hidden="true" />
                  )}
                  Create
                </Button>
              </form>
            </GlassCard>

            <GlassCard id="workspace-list" className="scroll-mt-24 p-5">
              <div className="flex items-center justify-between">
                <h2 className="font-heading text-base font-semibold text-white">
                  Your Workspaces ({workspaces.length})
                </h2>
                <Building2 className="h-4 w-4 text-cyan-300" aria-hidden="true" />
              </div>
              <div className="mt-4 space-y-2">
                {workspaces.map((ws) => {
                  const selected = ws.id === activeWorkspace?.id;
                  return (
                    <button
                      key={ws.id}
                      type="button"
                      onClick={() => selectWorkspace(ws.id)}
                      className={`flex w-full items-center justify-between gap-3 rounded-xl border px-4 py-3 text-left transition-colors cursor-pointer ${
                        selected
                          ? "border-violet-400/40 bg-violet-500/15 text-white"
                          : "border-white/10 bg-white/[0.02] text-slate-300 hover:border-white/20 hover:bg-white/[0.05]"
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-sm font-semibold">
                            {ws.name}
                          </span>
                          {ws.is_personal ? (
                            <Badge tone="cyan">Personal</Badge>
                          ) : null}
                        </div>
                        <p className="mt-0.5 text-xs text-slate-400">
                          Role: {ws.role.toUpperCase()} · {ws.member_count} member
                          {ws.member_count === 1 ? "" : "s"}
                        </p>
                      </div>
                      {selected ? (
                        <Check className="h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </GlassCard>
          </div>

          {/* Right Column: Selected Workspace Management */}
          <div className="space-y-6 lg:col-span-7">
            <GlassCard className="p-6">
              {loadingDetail || !detail ? (
                <div className="flex items-center gap-2 text-sm text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Loading workspace details...
                </div>
              ) : (
                <div className="space-y-6">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/10 pb-5">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="font-heading text-2xl font-semibold text-white">
                          {detail.name}
                        </h2>
                        <Badge tone="violet">{detail.role.toUpperCase()}</Badge>
                        {detail.is_personal ? (
                          <Badge tone="cyan">Personal Workspace</Badge>
                        ) : null}
                      </div>
                      <p className="mt-1 font-mono text-xs text-slate-400">
                        slug: {detail.slug}
                      </p>
                    </div>
                  </div>

                  {/* Rename Form */}
                  <form onSubmit={handleRename} className="space-y-2">
                    <label
                      htmlFor="rename-workspace"
                      className="flex items-center gap-1.5 text-xs font-medium text-slate-300"
                    >
                      <Pencil className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                      Rename Workspace (OWNER / ADMIN)
                    </label>
                    <div className="flex gap-2">
                      <Input
                        id="rename-workspace"
                        value={renameValue}
                        onChange={(e) => setRenameValue(e.target.value)}
                        disabled={!canManageWorkspace || renaming}
                      />
                      <Button
                        type="submit"
                        variant="glass"
                        disabled={
                          !canManageWorkspace ||
                          renaming ||
                          renameValue.trim() === detail.name
                        }
                      >
                        {renaming ? "Saving..." : "Save Name"}
                      </Button>
                    </div>
                  </form>

                  {/* Members Section */}
                  <div
                    id="workspace-members"
                    className="scroll-mt-24 space-y-4 border-t border-white/10 pt-5"
                  >
                    <div className="flex items-center justify-between">
                      <h3 className="flex items-center gap-2 font-heading text-base font-semibold text-white">
                        <Users className="h-4 w-4 text-violet-300" aria-hidden="true" />
                        Members ({detail.members.length})
                      </h3>
                    </div>

                    {canManageWorkspace ? (
                      <form
                        onSubmit={handleInvite}
                        className="grid gap-2 rounded-xl border border-white/10 bg-white/[0.02] p-3.5 sm:grid-cols-12"
                      >
                        <div className="sm:col-span-6">
                          <Input
                            type="email"
                            placeholder="registered-teammate@example.com"
                            value={inviteEmail}
                            onChange={(e) => setInviteEmail(e.target.value)}
                            disabled={inviting}
                            aria-label="Member email address"
                            className="h-9 text-xs"
                          />
                        </div>
                        <div className="sm:col-span-3">
                          <select
                            aria-label="Member role"
                            value={inviteRole}
                            onChange={(e) =>
                              setInviteRole(e.target.value as WorkspaceRole)
                            }
                            disabled={inviting}
                            className="h-9 w-full rounded-xl border border-white/15 bg-[#070B14] px-2.5 text-xs text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
                          >
                            {ROLE_OPTIONS.filter(
                              (role) =>
                                isOwner || (role !== "owner" && role !== "admin")
                            ).map((role) => (
                              <option key={role} value={role}>
                                {role.toUpperCase()}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="sm:col-span-3">
                          <Button
                            type="submit"
                            variant="glass"
                            size="sm"
                            disabled={inviting}
                            className="w-full"
                          >
                            <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                            {inviting ? "Adding..." : "Add"}
                          </Button>
                        </div>
                      </form>
                    ) : null}

                    <div className="space-y-2">
                      {detail.members.map((member) => {
                        const isSelf = member.user_id === user?.id;
                        const canEditMember =
                          isOwner ||
                          (detail.role === "admin" &&
                            member.role !== "owner" &&
                            member.role !== "admin");
                        return (
                          <div
                            key={member.id}
                            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-sm font-medium text-white">
                                {member.full_name}{" "}
                                {isSelf ? (
                                  <span className="text-xs text-cyan-300">
                                    (You)
                                  </span>
                                ) : null}
                              </p>
                              <p className="truncate text-xs text-slate-400">
                                {member.email}
                              </p>
                            </div>
                            <div className="flex items-center gap-2">
                              {canEditMember ? (
                                <select
                                  aria-label={`Role for ${member.email}`}
                                  value={member.role}
                                  onChange={(e) =>
                                    void handleRoleChange(
                                      member.user_id,
                                      e.target.value as WorkspaceRole
                                    )
                                  }
                                  className="h-8 rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-100"
                                >
                                  {ROLE_OPTIONS.filter(
                                    (role) =>
                                      isOwner ||
                                      (role !== "owner" && role !== "admin")
                                  ).map((role) => (
                                    <option key={role} value={role}>
                                      {role.toUpperCase()}
                                    </option>
                                  ))}
                                </select>
                              ) : (
                                <Badge tone="neutral">
                                  {member.role.toUpperCase()}
                                </Badge>
                              )}

                              {canEditMember && !isSelf ? (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  onClick={() =>
                                    void handleRemoveMember(
                                      member.user_id,
                                      member.email
                                    )
                                  }
                                  aria-label={`Remove ${member.email}`}
                                  className="h-8 px-2 text-rose-300 hover:bg-rose-500/15 hover:text-rose-200"
                                >
                                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                </Button>
                              ) : null}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Danger Zone */}
                  {isOwner && !detail.is_personal ? (
                    <div className="border-t border-rose-500/20 pt-5">
                      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-500/25 bg-rose-500/[0.06] p-4">
                        <div>
                          <p className="text-sm font-semibold text-rose-200">
                            Delete Workspace
                          </p>
                          <p className="text-xs text-rose-200/75">
                            Permanently removes this workspace and all memberships.
                          </p>
                        </div>
                        {confirmDelete ? (
                          <div className="flex items-center gap-2">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => setConfirmDelete(false)}
                              disabled={deleting}
                            >
                              Cancel
                            </Button>
                            <Button
                              type="button"
                              variant="glass"
                              size="sm"
                              onClick={() => void handleDelete()}
                              disabled={deleting}
                              className="border-rose-400/40 bg-rose-500/25 text-rose-100 hover:bg-rose-500/35"
                            >
                              {deleting ? "Deleting..." : "Confirm Delete"}
                            </Button>
                          </div>
                        ) : (
                          <Button
                            type="button"
                            variant="glass"
                            size="sm"
                            onClick={() => setConfirmDelete(true)}
                            className="border-rose-400/30 text-rose-200 hover:bg-rose-500/20"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                            Delete
                          </Button>
                        )}
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </GlassCard>
          </div>
        </div>
      </div>
    </AppShell>
  );
}
