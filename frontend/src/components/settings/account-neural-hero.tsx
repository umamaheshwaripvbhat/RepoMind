"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";

const NEURAL_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260912_104303_0c6d60b2-9353-408e-9449-585108a22fb5.mp4";
const NEURAL_POSTER_URL =
  "https://d2ol7oe51mr4n9.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/130837c4-0244-4f37-9c61-8d801d93fd29.jpg";

const SECURITY_PILLARS = [
  "Argon2id Hashing",
  "HttpOnly Cookies",
  "Fernet PAT Vault",
  "CSRF Validation",
];

interface AccountNeuralHeroProps {
  userName: string;
  userEmail: string;
  activeSessionsCount: number;
}

export function AccountNeuralHero({
  userName,
  userEmail,
  activeSessionsCount,
}: AccountNeuralHeroProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  // Honor prefers-reduced-motion by pausing the video on its first frame
  useEffect(() => {
    const video = videoRef.current;
    if (!video || typeof window === "undefined" || !window.matchMedia) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => {
      if (mq.matches) {
        video.pause();
      } else {
        void video.play().catch(() => {});
      }
    };
    sync();
    if (mq.addEventListener) {
      mq.addEventListener("change", sync);
      return () => mq.removeEventListener("change", sync);
    }
    return undefined;
  }, []);

  return (
    <section className="relative flex min-h-[540px] w-full flex-col justify-between overflow-hidden rounded-[28px] border border-white/15 bg-[#02060f] px-5 py-6 text-white shadow-[0_24px_64px_rgba(0,0,0,0.55)] sm:min-h-[600px] sm:px-8 sm:py-8">
      {/* Exact Golden/Blue Fibre-Optic Video Background + First-Frame Poster */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-[#03060c]"
      >
        <video
          ref={videoRef}
          className="absolute inset-0 h-full w-full object-cover object-center"
          autoPlay
          muted
          loop
          playsInline
          preload="auto"
          poster={NEURAL_POSTER_URL}
          src={NEURAL_VIDEO_URL}
        />
        <div className="neural-veil absolute inset-0" />
      </div>

      {/* Top Navigation Bar */}
      <header className="relative z-20 flex items-center justify-between gap-4">
        <a
          href="#profile-form"
          className="neural-lift inline-flex items-center gap-2 text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#9fe0ff] rounded"
          style={{ animationDelay: "0.1s" }}
        >
          {/* Exact Double-Slash Mark */}
          <svg
            viewBox="0 0 23 17"
            className="h-4 w-[22px] fill-white"
            aria-hidden="true"
          >
            <path d="M8.15 0.9 L4.55 0.9 L0.5 9.3 L4.1 9.3 Z" />
            <path d="M17.0 0 L13.4 0 L6.15 16.4 L9.75 16.4 Z" />
            <path d="M22.9 0 L19.3 0 L15.0 7.6 L18.6 7.6 Z" />
            <path d="M22.6 6.9 L19.0 6.9 L14.05 16.4 L17.65 16.4 Z" />
          </svg>
          <span className="font-heading text-sm font-medium tracking-[0.22em] text-white">
            ACCOUNT
          </span>
        </a>

        {/* Desktop Nav Links */}
        <nav
          aria-label="Account sections"
          className="hidden items-center gap-6 text-xs font-medium text-[#fbfdff] md:flex"
        >
          <a
            href="#profile-form"
            className="neural-lift transition-opacity hover:opacity-80"
            style={{ animationDelay: "0.18s" }}
          >
            Profile
          </a>
          <a
            href="#profile-form"
            className="neural-lift transition-opacity hover:opacity-80"
            style={{ animationDelay: "0.24s" }}
          >
            GitHub PAT
          </a>
          <Link
            href="/settings/ai"
            className="neural-lift transition-opacity hover:opacity-80"
            style={{ animationDelay: "0.3s" }}
          >
            AI Models
          </Link>
          <Link
            href="/settings/security"
            className="neural-lift inline-flex items-center gap-1.5 rounded-full border border-[rgba(196,214,232,0.72)] px-4 py-2 text-xs font-medium text-[#e8ecf0] transition-colors hover:bg-white/10"
            style={{ animationDelay: "0.36s" }}
          >
            <span>Security &amp; Sessions</span>
            <svg
              viewBox="0 0 10 9"
              className="h-2 w-2.5 fill-none stroke-[#fbfdff]"
              strokeWidth="1.2"
              aria-hidden="true"
            >
              <path d="M0 4.5 H9.1 M5.4 0.9 L9.2 4.5 L5.4 8.1" />
            </svg>
          </Link>
        </nav>

        {/* Mobile Hairline Burger */}
        <button
          type="button"
          onClick={() => setMenuOpen((prev) => !prev)}
          aria-expanded={menuOpen}
          aria-label="Account menu"
          className="inline-flex h-8 w-11 items-center justify-center rounded-full border border-[rgba(196,214,232,0.72)] bg-white/[0.04] backdrop-blur-md cursor-pointer md:hidden"
        >
          <svg
            viewBox="0 0 22 14"
            className="h-3.5 w-5 fill-none stroke-[#fbfdff]"
            strokeWidth="1.4"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M1 1 H21" />
            <path d="M1 7 H21" />
            <path d="M1 13 H21" />
          </svg>
        </button>
      </header>

      {/* Mobile Glass Dropdown */}
      {menuOpen ? (
        <div className="relative z-20 mt-3 flex flex-col gap-1 rounded-2xl border border-white/15 bg-[#060c16]/85 p-3 backdrop-blur-xl md:hidden">
          <a
            href="#profile-form"
            onClick={() => setMenuOpen(false)}
            className="rounded-xl px-3 py-2 text-sm text-[#fbfdff] hover:bg-white/10"
          >
            Profile &amp; GitHub PAT
          </a>
          <Link
            href="/settings/ai"
            onClick={() => setMenuOpen(false)}
            className="rounded-xl px-3 py-2 text-sm text-[#fbfdff] hover:bg-white/10"
          >
            LLM Providers &amp; AI Models
          </Link>
          <Link
            href="/settings/security"
            onClick={() => setMenuOpen(false)}
            className="mt-1 rounded-full border border-[rgba(196,214,232,0.72)] px-4 py-2 text-center text-sm text-[#e8ecf0]"
          >
            Security &amp; Sessions
          </Link>
        </div>
      ) : null}

      {/* Centered Hero */}
      <div className="relative z-10 my-auto flex flex-col items-center py-8 text-center">
        <h1 className="font-heading text-3xl font-normal leading-[1.12] tracking-[-0.015em] text-white sm:text-4xl lg:text-[42px]">
          <span className="neural-wipe block" style={{ animationDelay: "0.28s" }}>
            Profile &amp; Developer Credentials
          </span>
          <span className="neural-wipe block" style={{ animationDelay: "0.38s" }}>
            Encrypted at Rest, Ready on Target.
          </span>
        </h1>

        <p className="mt-4 max-w-md text-sm leading-relaxed text-[#a2a9b8] sm:text-base">
          <span className="neural-lift block" style={{ animationDelay: "0.56s" }}>
            Manage your RepoMind identity and encrypted GitHub PAT
          </span>
          <span className="neural-lift block" style={{ animationDelay: "0.64s" }}>
            for private repository ingestion.
          </span>
        </p>

        {/* Warm-Left / Cool-Right Stacked Glass CTA Pill */}
        <a
          href="#profile-form"
          className="neural-cta neural-lift mt-7 inline-flex items-center gap-3 px-7 py-3 text-sm font-medium text-white sm:text-[15px]"
          style={{ animationDelay: "0.74s" }}
        >
          <span>Edit Account Settings</span>
          <svg
            viewBox="0 0 16 11"
            className="h-2.5 w-4 fill-none stroke-white"
            strokeWidth="1.6"
            aria-hidden="true"
          >
            <path d="M0 5.5 H14.6 M10.3 1.2 L14.9 5.5 L10.3 9.8" />
          </svg>
        </a>

        {/* 4 Chevron-Prefixed Security Highlights */}
        <ul className="mt-8 grid grid-cols-2 gap-x-6 gap-y-3 text-left sm:grid-cols-4">
          {SECURITY_PILLARS.map((label, idx) => (
            <li
              key={label}
              className="neural-lift flex items-center gap-2 text-xs font-medium text-[#e2ebf5]"
              style={{ animationDelay: `${0.85 + idx * 0.07}s` }}
            >
              <svg
                viewBox="0 0 11 20"
                className="h-3.5 w-2 shrink-0 fill-none stroke-[rgba(214,232,250,0.9)]"
                strokeWidth="1.75"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M1.15 1.15 L9.6 10 L1.15 18.85" />
              </svg>
              <span>{label}</span>
            </li>
          ))}
        </ul>

        {/* Vertical Hairline Rule */}
        <span
          aria-hidden="true"
          className="neural-rule neural-draw mt-6 block h-9 w-px"
          style={{ animationDelay: "1.12s" }}
        />
      </div>

      {/* Bottom Footer Status */}
      <footer className="relative z-10 text-center text-xs text-[#f4f8fd]/85">
        <p className="neural-lift" style={{ animationDelay: "1.2s" }}>
          Signed in as <span className="font-medium text-white">{userName}</span>{" "}
          (<span className="font-mono text-[#e2ebf5]">{userEmail}</span>)
        </p>
        <p
          className="neural-lift mt-0.5 font-mono text-[11px] tabular-nums text-[#a2a9b8]"
          style={{ animationDelay: "1.26s" }}
        >
          {activeSessionsCount} active session
          {activeSessionsCount === 1 ? "" : "s"} · RepoMind Security Vault
        </p>
      </footer>
    </section>
  );
}
