"use client";

import { useState } from "react";
import Link from "next/link";
import { GitBranch, Menu, X } from "lucide-react";
import { AmbientPageVideo } from "@/components/ui/ambient-page-video";

const LUMEN_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260813_115057_94c3699b-0fd1-4124-bcf3-3626bb8c1f77.mp4";

const VERTICAL_POSITIONS = ["12.6%", "37.5%", "61.9%", "86.2%"];
const HORIZONTAL_POSITIONS = ["32.7%", "71.4%"];

interface RepoLumenHeroProps {
  repoId: string;
  repoName: string;
  branch: string;
  commitSha?: string | null;
  statusLabel: string;
  sourceType: string;
  fileCount: number;
  symbolCount: number;
  chunkCount: number;
}

function GridLines() {
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0">
      {VERTICAL_POSITIONS.map((left, i) => (
        <div
          key={`v-${left}`}
          className="lumen-grid-v absolute top-0 h-full w-px bg-white/[0.04]"
          style={{ left, animationDelay: `${600 + i * 100}ms` }}
        />
      ))}
      {HORIZONTAL_POSITIONS.map((top, i) => (
        <div
          key={`h-${top}`}
          className="lumen-grid-h absolute left-0 h-px w-full bg-white/[0.04]"
          style={{ top, animationDelay: `${800 + i * 150}ms` }}
        />
      ))}
      {HORIZONTAL_POSITIONS.map((top, hi) =>
        VERTICAL_POSITIONS.map((left, vi) => (
          <div
            key={`plus-${hi}-${vi}`}
            className="lumen-scale-in absolute"
            style={{
              top,
              left,
              animationDelay: `${1000 + (hi * 4 + vi) * 80}ms`,
            }}
          >
            <div className="absolute h-px w-[10px] -translate-x-1/2 -translate-y-1/2 bg-white/70" />
            <div className="absolute h-[10px] w-px -translate-x-1/2 -translate-y-1/2 bg-white/70" />
          </div>
        ))
      )}
    </div>
  );
}

function ConnectorLine({
  x1,
  y1,
  x2,
  y2,
  delay,
}: {
  x1: string;
  y1: string;
  x2: string;
  y2: string;
  delay: number;
}) {
  return (
    <svg
      aria-hidden="true"
      className="lumen-fade-in pointer-events-none absolute inset-0 h-full w-full"
      style={{ animationDelay: `${delay}ms` }}
    >
      <line
        x1={x1}
        y1={y1}
        x2={x2}
        y2={y2}
        stroke="rgba(255,255,255,0.25)"
        strokeWidth="1"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

export function RepoLumenHero({
  repoId,
  repoName,
  branch,
  commitSha,
  statusLabel,
  sourceType,
  fileCount,
  symbolCount,
  chunkCount,
}: RepoLumenHeroProps) {
  const [menuOpen, setMenuOpen] = useState(false);

  const navItems = [
    { number: "01", label: "EXPLORER", href: `/repos/${repoId}/explorer`, delay: 350 },
    { number: "02", label: "SEARCH_RAG", href: `/repos/${repoId}/search`, delay: 450 },
    { number: "03", label: "ARCH_GRAPH", href: `/repos/${repoId}/architecture`, delay: 550 },
    { number: "04", label: "IMPACT_LAB", href: `/repos/${repoId}/impact`, delay: 650 },
  ];

  const shortRef = commitSha
    ? `${branch}@${commitSha.slice(0, 7)}`
    : branch;

  const slashIndex = repoName.indexOf("/");
  const repoOwner = slashIndex > 0 ? repoName.slice(0, slashIndex) : null;
  const repoShortName = slashIndex > 0 ? repoName.slice(slashIndex + 1) : repoName;

  return (
    <>
      {/* Continuous Full-Page Glowing LŪMEN Video behind the entire Repository page */}
      <AmbientPageVideo
        src={LUMEN_VIDEO_URL}
        opacityClass="opacity-85"
        scrimClass="bg-gradient-to-b from-black/25 via-black/35 to-black/70"
      />
      <section className="relative h-[660px] w-full overflow-hidden border border-white/15 bg-black/20 backdrop-blur-[2px] md:h-[720px]">
        {/* Layer 1: Content */}
        <div className="relative z-10 h-full w-full">
          {/* Top Navigation — Clean Two-Row Layout (no crowding or right-edge cutoff) */}
          <nav className="absolute left-0 top-0 flex w-full flex-col gap-3 px-5 py-5 md:px-[35px] md:py-[24px]">
            {/* Row 1: Brand Wordmark + Live Telemetry Strip */}
            <div className="flex w-full items-center justify-between gap-4">
              <span
                className="lumen-fade-up shrink-0 whitespace-nowrap font-heading text-[18px] font-medium leading-[21px] text-white md:text-[21px]"
                style={{ animationDelay: "200ms" }}
              >
                REPOMIND ÍNDEX
              </span>

              {/* Right Status Telemetry Strip */}
              <div
                className="lumen-slide-right hidden shrink-0 items-center gap-3 whitespace-nowrap lg:flex"
                style={{ animationDelay: "600ms" }}
              >
                <span className="inline-flex items-center gap-1.5 font-mono text-[12px] leading-[15.6px] text-white">
                  <GitBranch
                    className="h-[14px] w-[14px] text-white"
                    strokeWidth={1.5}
                    aria-hidden="true"
                  />
                  {shortRef}
                </span>
                <span className="font-mono text-[12px] leading-[15.6px] text-[#AFDDFF]">
                  [ {statusLabel.toUpperCase()} ]
                </span>
                <span className="ml-2 inline-flex items-center gap-2 font-mono text-[12px] leading-[15.6px]">
                  <span className="text-white/80">SOURCE:</span>
                  <span className="rounded-[3px] bg-[#AFDDFF] px-[6px] py-[2px] font-medium text-black">
                    {sourceType.toUpperCase()}_REPO
                  </span>
                </span>
              </div>

              {/* Mobile Hamburger Button (< lg) */}
              <button
                type="button"
                onClick={() => setMenuOpen((prev) => !prev)}
                aria-label="Toggle menu"
                aria-expanded={menuOpen}
                className="lumen-fade-in relative ml-auto flex h-[40px] w-[40px] items-center justify-center cursor-pointer lg:hidden"
                style={{ animationDelay: "400ms" }}
              >
                <span
                  className={`absolute transition-all duration-300 ease-[cubic-bezier(0.76,0,0.24,1)] ${
                    menuOpen
                      ? "scale-50 rotate-90 opacity-0"
                      : "scale-100 rotate-0 opacity-100"
                  }`}
                >
                  <Menu className="h-[22px] w-[22px] text-white" strokeWidth={1.5} />
                </span>
                <span
                  className={`absolute transition-all duration-300 ease-[cubic-bezier(0.76,0,0.24,1)] ${
                    menuOpen
                      ? "scale-100 rotate-0 opacity-100"
                      : "scale-50 -rotate-90 opacity-0"
                  }`}
                >
                  <X className="h-[22px] w-[22px] text-white" strokeWidth={1.5} />
                </span>
              </button>
            </div>

            {/* Row 2: Numbered Section Links on their own clean row */}
            <div className="hidden flex-wrap items-center gap-x-7 gap-y-2 border-t border-white/10 pt-2.5 lg:flex">
              {navItems.map((item) => (
                <Link
                  key={item.number}
                  href={item.href}
                  className="lumen-fade-up flex items-center gap-[4px] whitespace-nowrap"
                  style={{ animationDelay: `${item.delay}ms` }}
                >
                  <span className="font-mono text-[12px] leading-[15.6px] text-[#AFDDFF]/80">
                    {item.number}.
                  </span>
                  <span className="text-[12px] leading-[15.6px] text-white transition-colors hover:text-[#AFDDFF]">
                    {item.label}
                  </span>
                </Link>
              ))}
            </div>
          </nav>

        {/* Mobile Menu Overlay */}
        <div
          className={`fixed inset-0 z-50 transition-all duration-500 ease-[cubic-bezier(0.76,0,0.24,1)] lg:hidden ${
            menuOpen ? "visible" : "invisible"
          }`}
        >
          <div
            onClick={() => setMenuOpen(false)}
            className={`absolute inset-0 bg-black/90 backdrop-blur-md transition-opacity duration-500 ease-[cubic-bezier(0.76,0,0.24,1)] ${
              menuOpen ? "opacity-100" : "opacity-0"
            }`}
          />
          <div
            className={`relative flex h-full flex-col px-5 pb-10 pt-24 transition-all duration-500 ease-[cubic-bezier(0.76,0,0.24,1)] ${
              menuOpen
                ? "translate-y-0 opacity-100"
                : "-translate-y-4 opacity-0"
            }`}
          >
            <button
              type="button"
              onClick={() => setMenuOpen(false)}
              aria-label="Close menu"
              className="absolute right-5 top-5 flex h-[40px] w-[40px] items-center justify-center cursor-pointer"
            >
              <X className="h-[22px] w-[22px] text-white" strokeWidth={1.5} />
            </button>

            <div className="flex flex-col gap-8">
              {navItems.map((item, i) => (
                <Link
                  key={item.number}
                  href={item.href}
                  onClick={() => setMenuOpen(false)}
                  className={`transition-all duration-500 ease-[cubic-bezier(0.76,0,0.24,1)] ${
                    menuOpen
                      ? "translate-x-0 opacity-100"
                      : "-translate-x-6 opacity-0"
                  }`}
                  style={{ transitionDelay: menuOpen ? `${150 + i * 75}ms` : "0ms" }}
                >
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-[14px] leading-[1] text-[#AFDDFF]/80">
                      {item.number}.
                    </span>
                    <span className="text-[28px] leading-[1.2] tracking-tight text-white">
                      {item.label}
                    </span>
                  </div>
                </Link>
              ))}
            </div>

            <div
              className={`mt-auto border-t border-white/10 pt-10 transition-all duration-500 ease-[cubic-bezier(0.76,0,0.24,1)] ${
                menuOpen
                  ? "translate-y-0 opacity-100"
                  : "translate-y-4 opacity-0"
              }`}
              style={{ transitionDelay: menuOpen ? "450ms" : "0ms" }}
            >
              <div className="mb-3 flex items-center gap-[10px]">
                <GitBranch className="h-[15px] w-[15px] text-white" strokeWidth={1.5} />
                <span className="font-mono text-[13px] leading-[15.6px] text-white">
                  {shortRef}
                </span>
                <span className="font-mono text-[13px] leading-[15.6px] text-[#AFDDFF]">
                  [ {statusLabel.toUpperCase()} ]
                </span>
              </div>
              <div className="flex items-center gap-[8px]">
                <span className="text-[13px] leading-[15.6px] text-white">
                  SOURCE:
                </span>
                <span className="rounded-[3px] bg-[#AFDDFF] px-[5px] py-[2px] font-mono text-[13px] leading-[15.6px] text-black">
                  {sourceType.toUpperCase()}_REPO
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Main Repository Heading (Exact 20px / 35px gutter, clean owner/repo split) */}
        <h1
          className="lumen-fade-up absolute left-5 top-[125px] max-w-[320px] font-heading font-normal text-white sm:top-[135px] sm:max-w-[440px] md:left-[35px] md:top-[155px] md:max-w-[520px]"
          style={{ animationDelay: "400ms" }}
        >
          {repoOwner ? (
            <>
              <span className="block truncate font-mono text-[14px] leading-snug text-white/65 sm:text-[16px]">
                {repoOwner} /
              </span>
              <span className="mt-1 block break-words text-[34px] leading-[1.04] tracking-[-0.02em] text-white sm:text-[46px] md:text-[56px]">
                {repoShortName}
              </span>
            </>
          ) : (
            <span className="block break-words text-[32px] leading-[1.04] tracking-[-0.02em] text-white sm:text-[44px] md:text-[52px]">
              {repoName}
            </span>
          )}
        </h1>

        {/* Full-Bleed Architectural Grid + 8 Plus Marks */}
        <GridLines />

        {/* Central Wireframe Telemetry Nodes + 6 Elbow Connector Lines (md+) */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 hidden md:block"
        >
          {/* Node 1: AST_PARSER */}
          <div
            className="lumen-slide-left absolute left-[26%] top-[15%]"
            style={{ animationDelay: "1100ms" }}
          >
            <span className="whitespace-nowrap font-mono text-[12px] leading-[15.6px] text-white">
              [ AST_PARSER ]
            </span>
            <p className="mt-[4px] max-w-[165px] text-[11px] leading-[14px] text-white/55">
              {fileCount} files &amp; {symbolCount} AST symbols extracted.
            </p>
          </div>
          <ConnectorLine x1="39%" y1="18%" x2="52%" y2="18%" delay={1200} />
          <ConnectorLine x1="52%" y1="18%" x2="60%" y2="27%" delay={1400} />
          <div
            className="lumen-scale-in absolute left-[60%] top-[27%] flex h-[84px] w-[84px] flex-col items-center justify-center border border-white/80 bg-black/45 backdrop-blur-sm lg:h-[100px] lg:w-[100px]"
            style={{ animationDelay: "1500ms" }}
          >
            <span className="font-mono text-lg font-medium tabular-nums text-white lg:text-2xl">
              {fileCount}
            </span>
            <span className="mt-0.5 font-mono text-[9px] tracking-[0.12em] text-[#AFDDFF]">
              FILES
            </span>
          </div>

          {/* Node 2: HYBRID_INDEX */}
          <div
            className="lumen-slide-left absolute left-[3%] top-[74%]"
            style={{ animationDelay: "1400ms" }}
          >
            <span className="whitespace-nowrap font-mono text-[12px] leading-[15.6px] text-white">
              [ HYBRID_INDEX ]
            </span>
            <p className="mt-[4px] max-w-[165px] text-[11px] leading-[14px] text-white/55">
              {chunkCount} indexed chunks across pgvector &amp; bm25s.
            </p>
          </div>
          <ConnectorLine x1="32%" y1="58%" x2="20%" y2="73%" delay={1500} />
          <ConnectorLine x1="20%" y1="73%" x2="6%" y2="73%" delay={1700} />
          <div
            className="lumen-scale-in absolute left-[32%] top-[58%] flex h-[84px] w-[84px] flex-col items-center justify-center border border-white/80 bg-black/45 backdrop-blur-sm lg:h-[100px] lg:w-[100px]"
            style={{ animationDelay: "1800ms" }}
          >
            <span className="font-mono text-lg font-medium tabular-nums text-white lg:text-2xl">
              {chunkCount}
            </span>
            <span className="mt-0.5 font-mono text-[9px] tracking-[0.12em] text-[#AFDDFF]">
              CHUNKS
            </span>
          </div>

          {/* Node 3: GRAPH_ENGINE */}
          <div
            className="lumen-slide-right absolute left-[78%] top-[50%]"
            style={{ animationDelay: "1700ms" }}
          >
            <span className="whitespace-nowrap font-mono text-[12px] leading-[15.6px] text-white">
              [ GRAPH_ENGINE ]
            </span>
            <p className="mt-[4px] max-w-[180px] text-[11px] leading-[14px] text-white/55">
              NetworkX architecture map &amp; reverse change-impact.
            </p>
          </div>
          <ConnectorLine x1="78%" y1="53%" x2="63%" y2="53%" delay={1800} />
          <ConnectorLine x1="63%" y1="53%" x2="50%" y2="63%" delay={2000} />
          <div
            className="lumen-scale-in absolute left-[50%] top-[63%] flex h-[84px] w-[84px] flex-col items-center justify-center border border-white/80 bg-black/45 backdrop-blur-sm lg:h-[100px] lg:w-[100px]"
            style={{ animationDelay: "2100ms" }}
          >
            <span className="font-mono text-lg font-medium tabular-nums text-white lg:text-2xl">
              {symbolCount}
            </span>
            <span className="mt-0.5 font-mono text-[9px] tracking-[0.12em] text-[#AFDDFF]">
              SYMBOLS
            </span>
          </div>
        </div>

        {/* Bottom Row (Exact 20px / 35px gutter) */}
        <div className="absolute bottom-5 left-5 right-5 flex flex-col items-start justify-between gap-5 md:bottom-[35px] md:left-[35px] md:right-[35px] md:flex-row md:items-end md:gap-0">
          {/* Square-Cornered #AFDDFF CTA Button */}
          <Link
            href={`/repos/${repoId}/explorer`}
            className="lumen-fade-up flex items-center gap-[10px] bg-[#AFDDFF] px-[16px] py-[10px] transition-colors hover:bg-[#c8e8ff] md:px-[20px] md:py-[12px]"
            style={{ animationDelay: "900ms" }}
          >
            <span className="text-[16px] leading-none text-black">&#10022;</span>
            <span className="text-[12px] uppercase leading-[15.6px] tracking-wide text-black md:text-[13px]">
              Explore Codebase
            </span>
          </Link>

          {/* Chamfered Bottom-Left Polygon Info Card */}
          <div
            className="lumen-slide-right relative hidden max-w-[280px] sm:block"
            style={{ animationDelay: "1100ms" }}
          >
            <span className="mb-[10px] inline-block bg-[#AFDDFF] px-[6px] py-[2px] font-mono text-[13px] leading-[15.6px] text-black">
              NOT JUST SEARCH — INTELLIGENCE
            </span>
            <div className="relative p-[20px]">
              <svg
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 h-full w-full"
                viewBox="0 0 280 168"
                preserveAspectRatio="none"
              >
                <polygon
                  points="0.5,0.5 279.5,0.5 279.5,167.5 30,167.5 0.5,137.5"
                  fill="none"
                  stroke="#AFDDFF"
                  strokeWidth="1"
                  vectorEffect="non-scaling-stroke"
                />
              </svg>
              <p className="relative mb-[18px] text-[13px] leading-[18px] text-white">
                Maps the architecture of this repository with AST symbols,
                hybrid retrieval, and grounded citations.
              </p>
              <Link
                href={`/chat?repoId=${repoId}`}
                className="relative font-mono text-[13px] leading-[15.6px] text-[#AFDDFF] hover:underline"
              >
                OPEN_AI_CHAT_WORKSPACE
              </Link>
            </div>
          </div>
        </div>
      </div>
    </section>
    </>
  );
}
