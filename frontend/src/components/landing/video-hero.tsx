"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { BrainCircuit, GitBranch, ShieldCheck } from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";

const HERO_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260809_012548_ef22562c-c0ae-4816-ad9d-f8922af4e6a7.mp4";

const NAV_LINKS = [
  { id: "home", label: "Home", href: "#top" },
  { id: "pipeline", label: "Pipeline", href: "#pipeline" },
  { id: "capabilities", label: "Capabilities", href: "#capabilities" },
  { id: "connectivity", label: "Live Status", href: "#connectivity" },
];

const HERO_STATS = [
  { glyph: "<", target: 384, suffix: "d", decimals: 0, label: "BGE Vector Dimensions" },
  { glyph: "%", target: 10, suffix: "+", decimals: 0, label: "RAG Eval Metrics" },
  { glyph: "*", target: 3, suffix: "", decimals: 0, label: "AST Languages" },
  { glyph: "#", target: 7, suffix: "", decimals: 0, label: "Intelligence Stages" },
];

function CountUpValue({
  target,
  suffix,
  decimals,
  index,
  active,
}: {
  target: number;
  suffix: string;
  decimals: number;
  index: number;
  active: boolean;
}) {
  const [display, setDisplay] = useState<string>(
    decimals > 0 ? target.toFixed(decimals) : String(target)
  );

  useEffect(() => {
    if (!active) return;
    if (
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      setDisplay(decimals > 0 ? target.toFixed(decimals) : String(target));
      return;
    }

    let rafId = 0;
    const duration = 1500 + index * 80;
    const startDelay = 480 + index * 90;

    const timer = window.setTimeout(() => {
      const startTime = performance.now();
      const tick = (now: number) => {
        const elapsed = now - startTime;
        const progress = Math.min(elapsed / duration, 1);
        const eased = 1 - Math.pow(1 - progress, 3);
        const val = target * eased;
        setDisplay(decimals > 0 ? val.toFixed(decimals) : String(Math.round(val)));
        if (progress < 1) {
          rafId = window.requestAnimationFrame(tick);
        }
      };
      rafId = window.requestAnimationFrame(tick);
    }, startDelay);

    return () => {
      window.clearTimeout(timer);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, [active, target, decimals, index]);

  return (
    <span className="tabular-nums">
      {display}
      {suffix}
    </span>
  );
}

export function VideoHero() {
  const { user, loading } = useAuth();
  const isAuthenticated = Boolean(user);
  const [activeNav, setActiveNav] = useState<string>("home");
  const [menuOpen, setMenuOpen] = useState(false);
  const [statsVisible, setStatsVisible] = useState(false);
  const statsRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = statsRef.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setStatsVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setStatsVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0.25 }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    const onResize = () => {
      if (window.innerWidth > 720) setMenuOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, []);

  const primaryCtaHref = !loading && isAuthenticated ? "/dashboard" : "/register";
  const primaryCtaLabel = !loading && isAuthenticated ? "Open Dashboard" : "Get Started";
  const authHref = !loading && isAuthenticated ? "/dashboard" : "/login";
  const authLabel = !loading && isAuthenticated ? "Dashboard" : "Sign in";

  return (
    <section
      id="top"
      className="relative flex min-h-[100dvh] w-full flex-col items-center justify-between overflow-hidden bg-black px-[clamp(14px,3vw,32px)] py-[clamp(16px,2.4vh,28px)] text-white"
    >
      {/* Exact Full-Bleed Background Video */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-black"
      >
        <video
          className="absolute inset-0 h-full w-full object-cover"
          autoPlay
          muted
          loop
          playsInline
        >
          <source src={HERO_VIDEO_URL} type="video/mp4" />
        </video>
        {/* Subtle bottom transition vignette into the dark canvas below the fold */}
        <div className="absolute inset-x-0 bottom-0 h-32 bg-gradient-to-b from-transparent to-[#070B14]" />
      </div>

      {/* 1) Floating Header */}
      <header className="hero-slide-down relative z-20 flex w-full max-w-[720px] shrink-0 items-center justify-between gap-[clamp(14px,2.8vw,28px)] md:justify-center">
        {/* Circular White Logo Mark */}
        <a
          href="#top"
          aria-label="RepoMind Home"
          className="grid h-12 w-12 shrink-0 place-items-center rounded-full bg-white text-[#111111] shadow-[0_4px_14px_rgba(0,0,0,0.16)] transition-transform duration-200 hover:scale-[1.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 md:h-[clamp(40px,4.4vw,46px)] md:w-[clamp(40px,4.4vw,46px)]"
        >
          <BrainCircuit className="h-[60%] w-[60%] stroke-[2.1]" aria-hidden="true" />
        </a>

        {/* Desktop White Nav Pill */}
        <nav
          aria-label="Primary sections"
          className="hidden h-[clamp(44px,5.2vw,48px)] max-w-[430px] flex-1 items-center justify-around rounded-full bg-white px-2 py-1 shadow-[0_4px_14px_rgba(0,0,0,0.16)] md:flex"
        >
          {NAV_LINKS.map((link) => {
            const isActive = activeNav === link.id;
            return (
              <a
                key={link.id}
                href={link.href}
                onClick={() => setActiveNav(link.id)}
                className={`flex h-full items-center px-3 text-[clamp(13px,1.4vw,15px)] font-medium tracking-[-0.01em] text-[#2e2e2e] transition-opacity ${
                  isActive ? "hero-nav-active opacity-100" : "opacity-50 hover:opacity-75"
                }`}
              >
                {link.label}
              </a>
            );
          })}
        </nav>

        {/* Desktop Dark Sign In / Dashboard Pill */}
        <Link
          href={authHref}
          className="hidden h-[clamp(44px,5.2vw,48px)] shrink-0 items-center justify-center rounded-full bg-[#28282a] px-5 text-[clamp(13px,1.4vw,14.5px)] font-medium text-[#c8c8c8] shadow-[0_4px_14px_rgba(0,0,0,0.16)] transition-all duration-200 hover:-translate-y-px hover:bg-[#323234] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70 md:inline-flex"
        >
          {authLabel}
        </Link>

        {/* Mobile Burger Button (<= 720px / md) */}
        <button
          type="button"
          onClick={() => setMenuOpen((prev) => !prev)}
          aria-expanded={menuOpen}
          aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
          className={`relative grid h-12 w-12 shrink-0 place-items-center rounded-full shadow-[0_4px_14px_rgba(0,0,0,0.16)] transition-colors duration-200 cursor-pointer md:hidden ${
            menuOpen ? "bg-white" : "bg-[#28282a]"
          }`}
        >
          <span className="flex flex-col items-center justify-center gap-[5px]">
            <span
              className={`block h-[1.5px] w-[18px] rounded-full transition-transform duration-200 ${
                menuOpen ? "translate-y-[6.5px] rotate-45 bg-[#111111]" : "bg-white"
              }`}
            />
            <span
              className={`block h-[1.5px] w-[18px] rounded-full transition-opacity duration-200 ${
                menuOpen ? "opacity-0 bg-[#111111]" : "bg-white"
              }`}
            />
            <span
              className={`block h-[1.5px] w-[18px] rounded-full transition-transform duration-200 ${
                menuOpen ? "-translate-y-[6.5px] -rotate-45 bg-[#111111]" : "bg-white"
              }`}
            />
          </span>
        </button>
      </header>

      {/* Mobile Overlay & White Sheet Menu */}
      {menuOpen ? (
        <div
          className="hero-overlay-in fixed inset-0 z-30 flex flex-col items-center bg-black/62 px-4 pt-20 backdrop-blur-[6px] md:hidden"
          onClick={() => setMenuOpen(false)}
        >
          <div
            className="hero-menu-in w-full max-w-[360px] rounded-[28px] bg-white px-[18px] pb-[20px] pt-[22px] shadow-[0_20px_60px_rgba(0,0,0,0.45)]"
            onClick={(e) => e.stopPropagation()}
          >
            <nav aria-label="Mobile sections" className="flex flex-col items-center gap-1">
              {NAV_LINKS.map((link) => {
                const isActive = activeNav === link.id;
                return (
                  <a
                    key={link.id}
                    href={link.href}
                    onClick={() => {
                      setActiveNav(link.id);
                      setMenuOpen(false);
                    }}
                    className={`flex w-full items-center justify-center rounded-2xl py-3.5 text-[16px] font-medium text-[#2e2e2e] transition-opacity ${
                      isActive
                        ? "hero-nav-active hero-nav-active-mobile opacity-100"
                        : "opacity-55 hover:opacity-85"
                    }`}
                  >
                    {link.label}
                  </a>
                );
              })}
            </nav>
            <div className="mt-4 pt-2">
              <Link
                href={authHref}
                onClick={() => setMenuOpen(false)}
                className="flex h-12 w-full items-center justify-center rounded-full bg-[#28282a] text-sm font-medium text-white shadow-[0_4px_14px_rgba(0,0,0,0.16)] transition-colors hover:bg-[#323234]"
              >
                {authLabel}
              </Link>
            </div>
          </div>
        </div>
      ) : null}

      {/* 2) Centered Hero Composition */}
      <div className="relative z-10 flex w-full max-w-[920px] flex-1 flex-col items-center justify-center py-8 text-center">
        {/* Overlapping Dark-Ringed Capability Pill */}
        <div
          className="hero-anim hero-trust-group mb-[clamp(16px,2.5vh,26px)] inline-flex items-center"
          style={{ animationDelay: "0.05s" }}
        >
          <div className="flex items-center">
            <span className="hero-trust-ring hero-trust-ring-1 relative z-[1] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px] sm:h-[40px] sm:w-[40px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
            <span className="hero-trust-ring hero-trust-ring-2 relative z-[2] -ml-[14px] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px] sm:-ml-[16px] sm:h-[40px] sm:w-[40px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <BrainCircuit className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
            <span className="hero-trust-ring hero-trust-ring-3 relative z-[4] -ml-[14px] flex h-[34px] w-[34px] items-center justify-center rounded-full border border-white/40 bg-[#28282a] p-[5px] sm:-ml-[16px] sm:h-[40px] sm:w-[40px]">
              <span className="flex h-full w-full items-center justify-center rounded-full bg-white text-[#111111]">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </span>
          </div>
          <div className="relative z-[3] -ml-[14px] flex h-[34px] items-center rounded-full border border-white/40 bg-[#28282a] pl-[22px] pr-4 text-[12px] font-medium text-[#c4c2c3] sm:-ml-[16px] sm:h-[40px] sm:pl-[25px] sm:pr-5 sm:text-[13.5px]">
            Tree-sitter · pgvector · NetworkX · Gemini
          </div>
        </div>

        {/* Exact 2-Line Solid-White Retro Dot-Matrix Headline */}
        <h1 className="font-dotmatrix w-full max-w-full overflow-hidden text-white font-normal leading-[1.08] tracking-[-0.06em] text-[clamp(24px,5.6vw,74px)] sm:leading-[1.12] sm:tracking-[-0.04em]">
          <span
            className="hero-headline-line whitespace-nowrap"
            style={{ animationDelay: "0.12s" }}
          >
            Codebase Intelligence
          </span>
          <span
            className="hero-headline-line whitespace-nowrap"
            style={{ animationDelay: "0.3s" }}
          >
            Designed To Evolve
          </span>
        </h1>

        {/* Subhead */}
        <p
          className="hero-anim mt-5 max-w-[min(540px,92%)] text-[clamp(15px,1.7vw,18px)] font-normal leading-[1.55] text-[#d0d0d0]/80"
          style={{ animationDelay: "0.28s" }}
        >
          Understand any repository with AST-aware chunking, hybrid retrieval,
          dependency graphs, and cited AI answers built for production.
        </p>

        {/* Glowing White Pill CTA */}
        <div
          className="hero-anim-pulse mt-7 flex flex-wrap items-center justify-center gap-3"
          style={{ animationDelay: "0.4s" }}
        >
          <Link
            href={primaryCtaHref}
            className="hero-cta-pill inline-flex items-center justify-center rounded-full px-[clamp(22px,3vw,28px)] py-[clamp(11px,1.6vh,13px)] text-[clamp(13.5px,1.5vw,14.5px)] font-semibold"
          >
            {primaryCtaLabel}
          </Link>
        </div>
      </div>

      {/* 3) Animated Stats Footer */}
      <div
        ref={statsRef}
        className="relative z-10 grid w-full max-w-[920px] shrink-0 grid-cols-2 gap-x-4 gap-y-5 pb-2 pt-4 sm:grid-cols-4"
      >
        {HERO_STATS.map((stat, idx) => (
          <div
            key={stat.label}
            className="hero-anim flex flex-col items-center text-center"
            style={{ animationDelay: `${0.5 + idx * 0.08}s` }}
          >
            <span
              aria-hidden="true"
              className="font-dotmatrix text-[clamp(22px,3vw,33px)] leading-none text-white"
            >
              {stat.glyph}
            </span>
            <p className="mt-1.5 text-[clamp(18px,2.2vw,26px)] font-medium tracking-[-0.025em] text-white">
              <CountUpValue
                target={stat.target}
                suffix={stat.suffix}
                decimals={stat.decimals}
                index={idx}
                active={statsVisible}
              />
            </p>
            <p className="mt-0.5 text-[clamp(11px,1.2vw,12.5px)] text-[#8e8e8e]">
              {stat.label}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}
