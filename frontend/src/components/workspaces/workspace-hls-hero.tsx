"use client";

import { ArrowDownRight, Building2, Plus, ShieldCheck, Users } from "lucide-react";
import { AmbientPageVideo } from "@/components/ui/ambient-page-video";

const DEFAULT_HLS_URL =
  "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8";
const FALLBACK_MP4_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260809_012548_ef22562c-c0ae-4816-ad9d-f8922af4e6a7.mp4";

interface WorkspaceHlsHeroProps {
  activeWorkspaceName: string;
  activeWorkspaceRole: string;
  workspaceCount: number;
  memberCount: number;
  hlsSrc?: string;
  onFocusCreate: () => void;
}

export function WorkspaceHlsHero({
  activeWorkspaceName,
  activeWorkspaceRole,
  workspaceCount,
  memberCount,
  hlsSrc = DEFAULT_HLS_URL,
  onFocusCreate,
}: WorkspaceHlsHeroProps) {
  return (
    <>
      {/* Continuous Full-Page HLS Video Background behind the entire Workspaces page */}
      <AmbientPageVideo
        src={FALLBACK_MP4_URL}
        hlsSrc={hlsSrc}
        opacityClass="opacity-70"
        scrimClass="bg-gradient-to-tr from-[#05070c]/90 via-[#05070c]/55 to-[#05070c]/30"
      />
      <section className="relative flex min-h-[430px] w-full flex-col justify-between overflow-hidden rounded-[28px] border border-white/15 bg-black/25 p-5 backdrop-blur-[2px] shadow-[0_24px_64px_rgba(0,0,0,0.45)] sm:min-h-[490px] sm:p-8">
        {/* Glassmorphic Navigation Header */}
      <header className="relative z-10 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/15 bg-white/[0.06] px-4 py-2.5 backdrop-blur-xl">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/20 bg-white/10 text-cyan-200">
            <Building2 className="h-4 w-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="truncate font-heading text-xs font-semibold text-white sm:text-sm">
              {activeWorkspaceName}
            </p>
            <p className="font-mono text-[10px] tracking-[0.06em] text-cyan-200/90">
              {activeWorkspaceRole.toUpperCase()} ACCESS
            </p>
          </div>
        </div>

        <nav
          aria-label="Workspace sections"
          className="hidden items-center gap-1 md:flex"
        >
          <a
            href="#create-workspace"
            className="rounded-xl px-3 py-1.5 text-xs font-medium text-slate-200/85 transition-colors hover:bg-white/10 hover:text-white"
          >
            Create Space
          </a>
          <a
            href="#workspace-list"
            className="rounded-xl px-3 py-1.5 text-xs font-medium text-slate-200/85 transition-colors hover:bg-white/10 hover:text-white"
          >
            Your Workspaces
          </a>
          <a
            href="#workspace-members"
            className="rounded-xl px-3 py-1.5 text-xs font-medium text-slate-200/85 transition-colors hover:bg-white/10 hover:text-white"
          >
            Team &amp; Roles
          </a>
        </nav>

        <div className="flex items-center gap-2 font-mono text-[11px] tabular-nums text-slate-200">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-black/40 px-3 py-1">
            <Users className="h-3 w-3 text-cyan-300" aria-hidden="true" />
            {workspaceCount} space{workspaceCount === 1 ? "" : "s"} ·{" "}
            {memberCount} member{memberCount === 1 ? "" : "s"}
          </span>
        </div>
      </header>

      {/* Bottom-Left Hero Content */}
      <div className="relative z-10 mt-auto max-w-xl pt-16 text-left sm:pt-24">
        <div className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.07] px-3 py-1 font-mono text-[11px] font-medium tracking-[0.06em] text-cyan-200 backdrop-blur-md">
          <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
          Workspace Access Control · RBAC
        </div>

        <h1 className="mt-4 font-display text-3xl font-normal tracking-[-0.02em] text-white sm:text-5xl sm:leading-[1.06]">
          Workspaces &amp; <span className="italic text-cyan-200">Members</span>
        </h1>

        <p className="mt-3 max-w-[48ch] text-sm leading-[1.65] text-slate-200/85 sm:text-[15px]">
          Isolate repositories by team, switch active environments instantly,
          and enforce OWNER, ADMIN, MEMBER, and VIEWER permissions across every
          API route.
        </p>

        <div className="mt-6 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onFocusCreate}
            className="hero-cta-pill inline-flex h-10 items-center gap-2 rounded-full px-5 text-sm font-semibold cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            New Workspace
          </button>
          <a
            href="#workspace-members"
            className="inline-flex h-10 items-center gap-2 rounded-full border border-white/20 bg-white/[0.08] px-5 text-sm font-medium text-white backdrop-blur-md transition-colors hover:bg-white/[0.15]"
          >
            Manage Members
            <ArrowDownRight className="h-4 w-4 text-cyan-300" aria-hidden="true" />
          </a>
        </div>
      </div>
    </section>
    </>
  );
}
