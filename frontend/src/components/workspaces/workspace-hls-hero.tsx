"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";

const GLOBE_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260912_104036_bd6924f6-3c8e-417e-8465-6d03c8c2e9e6.mp4";
const GLOBE_POSTER_URL =
  "https://d2ol7oe51mr4n9.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/82e7eb75-c65f-490a-99b5-f3d1cad54200.webp";

interface WorkspaceHlsHeroProps {
  activeWorkspaceName: string;
  activeWorkspaceRole: string;
  workspaceCount: number;
  memberCount: number;
  onFocusCreate: () => void;
}

function ArrowSvg({ className = "h-3 w-3.5" }: { className?: string }) {
  return (
    <svg
      className={`shrink-0 ${className}`}
      viewBox="0 0 12 10"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M0.8 5h10M7.1 1.4 10.9 5l-3.8 3.6"
        stroke="currentColor"
        strokeWidth="1.35"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/**
 * Full-page fixed dual-video cross-fading violet dot-matrix Earth globe
 * backdrop + centered masked-line-rise hero for the Workspaces section.
 */
export function WorkspaceHlsHero({
  activeWorkspaceName,
  activeWorkspaceRole,
  workspaceCount,
  memberCount,
  onFocusCreate,
}: WorkspaceHlsHeroProps) {
  const videoARef = useRef<HTMLVideoElement | null>(null);
  const videoBRef = useRef<HTMLVideoElement | null>(null);
  const [activeLayer, setActiveLayer] = useState<"A" | "B">("A");
  const [menuOpen, setMenuOpen] = useState(false);

  // Seamless 0.9s dual-video cross-fade at the 10s loop boundary
  useEffect(() => {
    const a = videoARef.current;
    const b = videoBRef.current;
    if (!a || !b) return;

    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (prefersReducedMotion) {
      a.removeAttribute("autoplay");
      a.pause();
      b.pause();
      try {
        a.currentTime = 0;
      } catch {}
      return;
    }

    const FADE = 0.9;
    let cur: HTMLVideoElement = a;
    let nxt: HTMLVideoElement = b;
    let curId: "A" | "B" = "A";
    let swapping = false;
    let swapTimer: number | null = null;

    const safePlay = (v: HTMLVideoElement) => {
      const p = v.play();
      if (p) p.catch(() => {});
    };

    safePlay(a);

    const tick = () => {
      if (swapping || !cur.duration) return;
      if (cur.duration - cur.currentTime > FADE) return;

      swapping = true;
      const out = cur;
      const nextId: "A" | "B" = curId === "A" ? "B" : "A";
      try {
        nxt.currentTime = 0;
      } catch {}
      safePlay(nxt);
      setActiveLayer(nextId);

      const prevCur = cur;
      cur = nxt;
      nxt = prevCur;
      curId = nextId;

      swapTimer = window.setTimeout(() => {
        out.pause();
        try {
          out.currentTime = 0;
        } catch {}
        swapping = false;
      }, FADE * 1000 + 100);
    };

    a.addEventListener("timeupdate", tick);
    b.addEventListener("timeupdate", tick);

    return () => {
      a.removeEventListener("timeupdate", tick);
      b.removeEventListener("timeupdate", tick);
      if (swapTimer !== null) window.clearTimeout(swapTimer);
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <>
      {/* Continuous Full-Page Dual-Video Cross-Fading Violet Globe Backdrop */}
      <div
        role="img"
        aria-label="Stylised globe of Earth rendered as a purple dot matrix against a starfield, slowly rotating"
        className="pointer-events-none fixed inset-0 z-0 overflow-hidden bg-black"
      >
        <video
          ref={videoARef}
          className={`absolute inset-0 h-full w-full object-cover object-[51%_8%] transition-opacity duration-[900ms] ease-linear ${
            activeLayer === "A" ? "opacity-85" : "opacity-0"
          }`}
          autoPlay
          muted
          loop
          playsInline
          preload="auto"
          disablePictureInPicture
          aria-hidden="true"
          poster={GLOBE_POSTER_URL}
        >
          <source src={GLOBE_VIDEO_URL} type="video/mp4" />
        </video>
        <video
          ref={videoBRef}
          className={`absolute inset-0 h-full w-full object-cover object-[51%_8%] transition-opacity duration-[900ms] ease-linear ${
            activeLayer === "B" ? "opacity-85" : "opacity-0"
          }`}
          muted
          loop
          playsInline
          preload="auto"
          disablePictureInPicture
          aria-hidden="true"
          poster={GLOBE_POSTER_URL}
        >
          <source src={GLOBE_VIDEO_URL} type="video/mp4" />
        </video>
        <div className="absolute inset-0 bg-gradient-to-b from-black/35 via-black/30 to-black/75" />
      </div>

      {/* Centered Foreground Hero Section */}
      <section className="relative flex min-h-[500px] w-full flex-col justify-between overflow-hidden rounded-[28px] border border-white/10 bg-black/15 px-5 py-6 text-white backdrop-blur-[1px] sm:min-h-[560px] sm:px-8 sm:py-7">
        {/* Top Floating Nav Bar */}
        <header className="relative z-20 flex items-center justify-between gap-4">
          <a
            href="#workspace-list"
            className="ws-pill-in font-heading text-xl font-extrabold tracking-tight text-white sm:text-2xl"
            style={{ animationDelay: "0.35s" }}
          >
            Workspaces
          </a>

          {/* Desktop Center Nav Links */}
          <nav
            aria-label="Workspace sections"
            className="hidden items-center gap-6 text-xs font-medium text-[#ededed] lg:flex"
          >
            <a
              href="#create-workspace"
              className="transition-colors hover:text-white"
            >
              Create Space
            </a>
            <a
              href="#workspace-list"
              className="transition-colors hover:text-white"
            >
              Your Workspaces
            </a>
            <a
              href="#workspace-members"
              className="transition-colors hover:text-white"
            >
              Team &amp; Roles
            </a>
            <Link
              href="/dashboard"
              className="transition-colors hover:text-white"
            >
              Repositories
            </Link>
            <Link
              href="/settings/ai"
              className="transition-colors hover:text-white"
            >
              AI Models
            </Link>
          </nav>

          {/* Desktop Right Pills */}
          <div className="hidden items-center gap-2 lg:flex">
            <span className="inline-flex h-8 items-center rounded-full bg-[#181818] px-3.5 font-mono text-[11px] font-medium tabular-nums text-[#e8e8e8]">
              {workspaceCount} Space{workspaceCount === 1 ? "" : "s"} ·{" "}
              {memberCount} Member{memberCount === 1 ? "" : "s"}
            </span>
            <button
              type="button"
              onClick={onFocusCreate}
              className="inline-flex h-8 items-center gap-2 rounded-full bg-[#fdfdfd] px-4 text-xs font-medium text-[#050505] transition-colors hover:bg-white cursor-pointer"
            >
              <span>New Space</span>
              <ArrowSvg className="h-2.5 w-3" />
            </button>
          </div>

          {/* Mobile Burger Pill (< lg) */}
          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            aria-expanded={menuOpen}
            aria-label={menuOpen ? "Close menu" : "Open menu"}
            className="inline-flex h-9 w-11 items-center justify-center rounded-full bg-[#181818] cursor-pointer lg:hidden"
          >
            <span className="relative block h-[1.5px] w-4 rounded-full bg-[#ededed] before:absolute before:-top-[5px] before:left-0 before:h-[1.5px] before:w-4 before:rounded-full before:bg-[#ededed] after:absolute after:top-[5px] after:left-0 after:h-[1.5px] after:w-4 after:rounded-full after:bg-[#ededed]" />
          </button>
        </header>

        {/* Mobile Frosted Menu Panel */}
        {menuOpen ? (
          <nav
            aria-label="Mobile workspace links"
            className="absolute right-5 top-16 z-30 flex w-[min(300px,calc(100%-40px))] flex-col rounded-[20px] border border-white/10 bg-[#0a0a0c]/90 p-2.5 shadow-[0_24px_60px_rgba(0,0,0,0.55)] backdrop-blur-xl lg:hidden"
          >
            <a
              href="#create-workspace"
              onClick={() => setMenuOpen(false)}
              className="rounded-xl px-3.5 py-2.5 text-sm font-medium text-[#ededed] hover:bg-white/5 hover:text-white"
            >
              Create Space
            </a>
            <a
              href="#workspace-list"
              onClick={() => setMenuOpen(false)}
              className="rounded-xl px-3.5 py-2.5 text-sm font-medium text-[#ededed] hover:bg-white/5 hover:text-white"
            >
              Your Workspaces
            </a>
            <a
              href="#workspace-members"
              onClick={() => setMenuOpen(false)}
              className="rounded-xl px-3.5 py-2.5 text-sm font-medium text-[#ededed] hover:bg-white/5 hover:text-white"
            >
              Team &amp; Roles
            </a>
            <div className="my-2 h-px bg-white/10" />
            <button
              type="button"
              onClick={() => {
                setMenuOpen(false);
                onFocusCreate();
              }}
              className="flex w-full items-center justify-center gap-2 rounded-2xl bg-[#fdfdfd] px-4 py-3 text-sm font-semibold text-[#050505] hover:bg-white cursor-pointer"
            >
              <span>New Workspace</span>
              <ArrowSvg className="h-3 w-3.5" />
            </button>
          </nav>
        ) : null}

        {/* Centered Hero Content */}
        <div className="relative z-10 my-auto flex flex-col items-center py-10 text-center sm:py-14">
          <p className="ws-pill-in mb-4 rounded-full border border-white/15 bg-black/55 px-3.5 py-1 font-mono text-[11px] font-medium text-violet-200 backdrop-blur-md">
            {activeWorkspaceName} · {activeWorkspaceRole.toUpperCase()}
          </p>

          {/* Two-line Masked Rising Headline */}
          <h1 className="font-heading text-4xl font-medium leading-[1.03] tracking-[-0.025em] text-white sm:text-6xl lg:text-[74px]">
            <span className="block overflow-hidden pt-1">
              <span className="ws-line-rise" style={{ animationDelay: "0.12s" }}>
                Workspace
              </span>
            </span>
            <span className="block overflow-hidden pb-1">
              <span className="ws-line-rise" style={{ animationDelay: "0.22s" }}>
                Governance
              </span>
            </span>
          </h1>

          {/* Subtitle with Blur-Settle Reveal */}
          <p
            className="ws-sub-in mt-4 max-w-[48ch] text-sm font-light leading-[1.62] text-[#f6f6f6]/90 sm:text-base"
            style={{ animationDelay: "0.45s" }}
          >
            Isolate repositories by team, switch active environments instantly,
            and enforce OWNER, ADMIN, MEMBER, and VIEWER permissions across
            every route.
          </p>

          {/* Dual Pill CTAs */}
          <div className="mt-7 flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              onClick={onFocusCreate}
              className="ws-pill-in inline-flex h-11 items-center gap-2.5 rounded-full bg-[#fdfdfd] px-5 text-sm font-medium text-[#050505] transition-colors hover:bg-white cursor-pointer"
              style={{ animationDelay: "0.68s" }}
            >
              <span>New Workspace</span>
              <ArrowSvg />
            </button>
            <a
              href="#workspace-members"
              className="ws-pill-in inline-flex h-11 items-center gap-2.5 rounded-full border border-white/[0.12] bg-black/75 px-5 text-sm font-medium text-[#d9d9d9] backdrop-blur-sm transition-colors hover:border-white/20 hover:bg-black/65 hover:text-white"
              style={{ animationDelay: "0.75s" }}
            >
              <span>Manage Members</span>
              <ArrowSvg />
            </a>
          </div>
        </div>
      </section>
    </>
  );
}
