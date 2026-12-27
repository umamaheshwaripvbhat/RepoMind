"use client";

import {
  BrainCircuit,
  FileArchive,
  GitBranch,
  Github,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";

const HERO_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260809_012548_ef22562c-c0ae-4816-ad9d-f8922af4e6a7.mp4";

interface DashboardVideoHeroProps {
  workspaceName: string;
  workspaceRole: string;
  connectedRepos: number;
  inventoriedFiles: number;
  secretFindings: number;
  readyRepos: number;
  loading: boolean;
  canAddRepo: boolean;
  onRefresh: () => void;
  onOpenZip: () => void;
  onOpenGitHub: () => void;
}

export function DashboardVideoHero({
  workspaceName,
  workspaceRole,
  connectedRepos,
  inventoriedFiles,
  secretFindings,
  readyRepos,
  loading,
  canAddRepo,
  onRefresh,
  onOpenZip,
  onOpenGitHub,
}: DashboardVideoHeroProps) {
  const stats = [
    {
      glyph: "<",
      value: connectedRepos.toLocaleString(),
      label: "Connected Repositories",
      tone: "text-white",
    },
    {
      glyph: "#",
      value: inventoriedFiles.toLocaleString(),
      label: "Inventoried Files",
      tone: "text-white",
    },
    {
      glyph: "%",
      value: secretFindings.toLocaleString(),
      label: "Secret Scan Findings",
      tone: secretFindings > 0 ? "text-amber-300" : "text-emerald-300",
    },
    {
      glyph: "*",
      value: readyRepos.toLocaleString(),
      label: "Ready To Explore",
      tone: "text-white",
    },
  ];

  return (
    <section className="relative overflow-hidden rounded-[28px] border border-white/15 bg-black px-5 py-8 shadow-[0_20px_60px_rgba(0,0,0,0.45)] sm:px-8 sm:py-10">
      {/* Exact Full-Bleed Looping Video Background */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-black"
      >
        <video
          className="absolute inset-0 h-full w-full object-cover opacity-80"
          autoPlay
          muted
          loop
          playsInline
        >
          <source src={HERO_VIDEO_URL} type="video/mp4" />
        </video>
        <div className="absolute inset-0 bg-gradient-to-b from-black/45 via-black/35 to-black/80" />
      </div>

      {/* Foreground Content */}
      <div className="relative z-10 flex flex-col items-center text-center">
        {/* Overlapping Dark-Ringed Workspace Pill */}
        <div className="hero-trust-group mb-5 inline-flex items-center">
          <div className="flex items-center">
            <span className="hero-trust-ring hero-trust-ring-1 relative z-[1] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
            <span className="hero-trust-ring hero-trust-ring-2 relative z-[2] -ml-[14px] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <BrainCircuit className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
            <span className="hero-trust-ring hero-trust-ring-3 relative z-[4] -ml-[14px] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
          </div>
          <div className="relative z-[3] -ml-[14px] flex h-[34px] items-center rounded-full border border-white/40 bg-[#28282a] pl-[22px] pr-4 text-[12px] font-medium text-[#c4c2c3]">
            {workspaceName} · {workspaceRole.toUpperCase()}
          </div>
        </div>

        {/* Solid-White Retro Dot-Matrix Dashboard Title */}
        <h1 className="font-dotmatrix max-w-full text-[clamp(24px,4.5vw,52px)] font-normal leading-[1.08] tracking-[-0.04em] text-white">
          Repository Dashboard
        </h1>

        <p className="mt-3 max-w-[520px] text-sm leading-[1.6] text-[#d0d0d0]/85 sm:text-[15px]">
          Connect GitHub repositories or upload ZIP archives for secret
          scanning, AST parsing, hybrid RAG indexing, and graph intelligence.
        </p>

        {/* Action Pills */}
        <div className="mt-6 flex flex-wrap items-center justify-center gap-2.5">
          {canAddRepo ? (
            <>
              <button
                type="button"
                onClick={onOpenGitHub}
                className="hero-cta-pill inline-flex h-10 items-center gap-2 rounded-full px-5 text-sm font-semibold cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80"
              >
                <Github className="h-4 w-4" aria-hidden="true" />
                Add GitHub Repo
              </button>
              <button
                type="button"
                onClick={onOpenZip}
                className="inline-flex h-10 items-center gap-2 rounded-full border border-white/25 bg-[#28282a] px-5 text-sm font-medium text-[#e4e4e7] shadow-[0_4px_14px_rgba(0,0,0,0.16)] transition-all duration-200 hover:-translate-y-px hover:bg-[#323234] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70"
              >
                <FileArchive className="h-4 w-4" aria-hidden="true" />
                Upload ZIP
              </button>
            </>
          ) : null}
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            aria-label="Refresh repositories"
            className="inline-flex h-10 items-center gap-2 rounded-full border border-white/15 bg-black/50 px-4 text-sm font-medium text-[#c8c8c8] backdrop-blur-md transition-colors hover:bg-white/10 hover:text-white disabled:opacity-50 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70"
          >
            <RefreshCw
              className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            Refresh
          </button>
        </div>

        {/* Integrated 4-Metric Retro Dot-Matrix Stats Bar */}
        <div className="mt-8 grid w-full max-w-[780px] grid-cols-2 gap-4 border-t border-white/15 pt-6 sm:grid-cols-4">
          {stats.map((stat) => (
            <div key={stat.label} className="flex flex-col items-center">
              <span
                aria-hidden="true"
                className="font-dotmatrix text-[clamp(18px,2.4vw,26px)] leading-none text-white"
              >
                {stat.glyph}
              </span>
              <p
                className={`mt-1.5 text-[clamp(18px,2vw,24px)] font-medium tabular-nums tracking-[-0.025em] ${stat.tone}`}
              >
                {stat.value}
              </p>
              <p className="mt-0.5 text-[11.5px] text-[#a1a1aa]">{stat.label}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
