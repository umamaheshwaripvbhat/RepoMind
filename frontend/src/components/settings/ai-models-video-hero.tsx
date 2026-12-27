"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, ArrowUpRight, Menu, X } from "lucide-react";
import { ShinyText } from "@/components/settings/shiny-text";

const AI_MODELS_VIDEO_URL =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260328_105406_16f4600d-7a92-4292-b96e-b19156c7830a.mp4";

interface AIModelsVideoHeroProps {
  configuredCount: number;
  totalProviders: number;
  activeModelLabel: string;
}

const NAV_LINKS = [
  { label: "Providers", href: "#provider-cards", external: false },
  { label: "RAG Defaults", href: "#workspace-defaults", external: false },
  { label: "AI Chat", href: "/chat", external: false },
  { label: "Dashboard", href: "/dashboard", external: false },
  { label: "Workspaces", href: "/workspaces", external: false },
  { label: "Account", href: "/settings", external: true },
];

export function AIModelsVideoHero({
  configuredCount,
  totalProviders,
  activeModelLabel,
}: AIModelsVideoHeroProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  return (
    <section className="relative flex min-h-[560px] w-full flex-col justify-between overflow-hidden rounded-[28px] border border-white/15 bg-black text-white shadow-[0_24px_64px_rgba(0,0,0,0.55)] lg:min-h-[640px]">
      {/* Exact Full-Screen Looping CloudFront Video Background */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-black"
      >
        <video
          className="absolute inset-0 h-full w-full object-cover opacity-80"
          autoPlay
          loop
          muted
          playsInline
        >
          <source src={AI_MODELS_VIDEO_URL} type="video/mp4" />
        </video>
        <div className="absolute inset-0 bg-gradient-to-b from-black/55 via-black/35 to-black/75" />
      </div>

      {/* Foreground Content */}
      <div className="relative z-10 mx-auto flex w-full max-w-7xl flex-1 flex-col justify-between px-5 py-6 sm:px-8 sm:py-8">
        {/* Top Navigation Bar */}
        <header className="flex items-center justify-between gap-4">
          {/* Circular 2px white-bordered emblem with inner filled white circle */}
          <a
            href="#provider-cards"
            className="inline-flex items-center gap-2.5 text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 rounded-full"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-full border-2 border-white">
              <span className="h-3 w-3 rounded-full bg-white" />
            </span>
            <span className="font-heading text-sm font-semibold tracking-tight text-white">
              RepoMind AI
            </span>
          </a>

          {/* Desktop Rounded Pill Nav Container */}
          <nav
            aria-label="AI Models navigation"
            className="hidden items-center gap-1 rounded-full border border-gray-700 bg-black/45 px-3 py-1.5 backdrop-blur-md lg:flex"
          >
            {NAV_LINKS.map((item) =>
              item.href.startsWith("#") ? (
                <a
                  key={item.label}
                  href={item.href}
                  className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-sm text-white/80 transition-colors hover:text-white"
                >
                  {item.label}
                </a>
              ) : (
                <Link
                  key={item.label}
                  href={item.href}
                  className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-sm text-white/80 transition-colors hover:text-white"
                >
                  {item.label}
                  {item.external ? (
                    <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : null}
                </Link>
              )
            )}
          </nav>

          {/* Mobile Hamburger Button (< lg) */}
          <button
            type="button"
            onClick={() => setMobileMenuOpen((prev) => !prev)}
            aria-expanded={mobileMenuOpen}
            aria-label={mobileMenuOpen ? "Close AI menu" : "Open AI menu"}
            className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-gray-700 bg-black/50 text-white/85 backdrop-blur-md transition-colors hover:text-white cursor-pointer lg:hidden"
          >
            {mobileMenuOpen ? (
              <X className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Menu className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </header>

        {/* Mobile Dropdown Links */}
        {mobileMenuOpen ? (
          <div className="mt-3 flex flex-col gap-1 rounded-2xl border border-gray-700 bg-black/85 p-3 backdrop-blur-xl lg:hidden">
            {NAV_LINKS.map((item) =>
              item.href.startsWith("#") ? (
                <a
                  key={item.label}
                  href={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className="rounded-xl px-3 py-2 text-sm text-white/80 hover:bg-white/10 hover:text-white"
                >
                  {item.label}
                </a>
              ) : (
                <Link
                  key={item.label}
                  href={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className="inline-flex items-center justify-between rounded-xl px-3 py-2 text-sm text-white/80 hover:bg-white/10 hover:text-white"
                >
                  <span>{item.label}</span>
                  {item.external ? (
                    <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : null}
                </Link>
              )
            )}
          </div>
        ) : null}

        {/* Two-Column Intro Section (below nav) */}
        <div className="mt-8 grid gap-4 lg:grid-cols-2 lg:items-start">
          <p className="max-w-md text-sm leading-relaxed text-white/80 md:text-base">
            Configure server-side Gemini, OpenAI, and Ollama routing with
            pre-first-token fallback, hybrid retrieval defaults, and strict API
            key isolation.
          </p>
          <p className="text-sm font-medium text-white/80 md:text-base lg:text-right">
            {configuredCount} of {totalProviders} Providers Active ·{" "}
            <span className="font-mono text-white">{activeModelLabel}</span>
          </p>
        </div>

        {/* Centered Hero Section */}
        <div className="my-auto flex flex-col items-center py-10 text-center sm:py-14">
          <p className="mb-4 text-xs uppercase tracking-tight text-white/80 md:text-sm">
            LLM Providers &amp; RAG Defaults · Server-Side Guarded
          </p>

          <h1 className="font-heading text-5xl font-medium leading-[0.88] tracking-tighter text-white sm:text-6xl md:text-7xl lg:text-8xl">
            <span className="block text-white">Control</span>
            <span className="block pt-1">
              <ShinyText text="AI Intelligence." speedSeconds={3} />
            </span>
          </h1>

          {/* Black Rounded-Full CTA Button with Group Hover Arrow */}
          <div className="mt-8">
            <a
              href="#workspace-defaults"
              className="group inline-flex items-center gap-2.5 rounded-full border border-white/15 bg-black px-6 py-3 text-sm font-medium text-white transition-colors duration-200 hover:bg-gray-900 md:px-8 md:py-4"
            >
              <span>Configure Model Defaults</span>
              <ArrowRight
                className="h-4 w-4 transition-transform duration-200 group-hover:translate-x-1"
                aria-hidden="true"
              />
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
