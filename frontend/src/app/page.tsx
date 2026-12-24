import {
  Activity,
  ArrowDown,
  BarChart3,
  BrainCircuit,
  GitBranch,
  Layers,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { LandingAuthActions } from "@/components/landing/landing-auth-actions";
import { PipelineExplorer } from "@/components/landing/pipeline-explorer";
import { SystemStatusPanel } from "@/components/landing/system-status-panel";
import { Badge } from "@/components/ui/badge";
import { GlassCard } from "@/components/ui/card";

const CORE_CAPABILITIES = [
  {
    title: "AST-Aware Code Parsing",
    description:
      "Tree-sitter parses Python, JavaScript, and TypeScript into whole functions, classes, and imports with exact source line coordinates.",
    tag: "Stage 3",
    icon: Terminal,
  },
  {
    title: "Hybrid Retrieval + Graph Context",
    description:
      "Combines PostgreSQL pgvector (384d), atomically versioned bm25s, Reciprocal Rank Fusion, Cross-Encoder reranking, and 1-hop NetworkX context.",
    tag: "Stages 4–7",
    icon: Layers,
  },
  {
    title: "Honest Dependency & Impact Graphs",
    description:
      "Interactive React Flow architecture maps backed by NetworkX that clearly label static_verified, inferred, and unresolved edges.",
    tag: "Stages 7–8",
    icon: GitBranch,
  },
  {
    title: "Measurable RAG Evaluation",
    description:
      "Tracks Recall@5, Precision@5, MRR, nDCG@5, Context Precision, Faithfulness, Citation Accuracy, latency, tokens, and cost across 5 strategies.",
    tag: "Stage 9",
    icon: BarChart3,
  },
  {
    title: "Security-First Workspace Isolation",
    description:
      "Argon2id auth, HttpOnly cookies, CSRF protection, workspace RBAC, Zip-Slip/SSRF guards, and pre-LLM secret redaction.",
    tag: "Stages 1–2",
    icon: ShieldCheck,
  },
  {
    title: "Durable Worker & SSE Architecture",
    description:
      "Celery workers execute heavy indexing and chat runs asynchronously, publishing reconnectable Redis Stream events with cooperative cancellation.",
    tag: "Stages 0 & 6",
    icon: Activity,
  },
];

const ROADMAP_STAGES = [
  { stage: "Stage 0", title: "Foundation & Docker Setup", status: "Done" },
  { stage: "Stage 1", title: "Auth, HttpOnly Cookies, CSRF & Workspaces", status: "Done" },
  { stage: "Stage 2", title: "GitHub/ZIP Ingestion, Secret Scan & Dashboard", status: "Done" },
  { stage: "Stage 3", title: "Tree-sitter Parsing & AST Chunking", status: "Done" },
  { stage: "Stage 4", title: "BGE Embeddings, pgvector, BM25S, RRF & Rerank", status: "Done" },
  { stage: "Stage 5", title: "Gemini/OpenAI/Ollama Chat, Citations & SSE Runs", status: "Active" },
  { stage: "Stage 6", title: "NetworkX Dependency Graph & Graph-Enhanced RAG", status: "Planned" },
  { stage: "Stage 7", title: "Code Change-Impact Analysis", status: "Planned" },
  { stage: "Stage 8", title: "10-Metric RAG Evaluation Dashboard & Hardening", status: "Planned" },
];

export default function LandingPage() {
  return (
    <div className="relative min-h-screen">
      {/* Top Frosted Navigation Bar */}
      <header className="sticky top-0 z-40 border-b border-white/10 bg-[#070B14]/75 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
          <a
            href="#top"
            className="flex items-center gap-2.5 text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70 rounded-lg"
          >
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 text-slate-950 shadow-lg shadow-violet-500/20">
              <BrainCircuit className="h-5 w-5" aria-hidden="true" />
            </span>
            <span className="font-heading text-lg font-bold tracking-tight">
              RepoMind
            </span>
          </a>

          <nav aria-label="Primary sections" className="hidden items-center gap-6 md:flex">
            <a
              href="#pipeline"
              className="text-sm text-slate-300 transition-colors hover:text-white"
            >
              RAG Pipeline
            </a>
            <a
              href="#capabilities"
              className="text-sm text-slate-300 transition-colors hover:text-white"
            >
              Capabilities
            </a>
            <a
              href="#connectivity"
              className="text-sm text-slate-300 transition-colors hover:text-white"
            >
              Live Status
            </a>
            <a
              href="#roadmap"
              className="text-sm text-slate-300 transition-colors hover:text-white"
            >
              Roadmap
            </a>
          </nav>

          <LandingAuthActions />
        </div>
      </header>

      <main id="top" className="mx-auto max-w-6xl space-y-24 px-4 pb-24 pt-16 sm:px-6 sm:pt-20">
        {/* Hero Section */}
        <section className="relative text-center">
          <div className="mx-auto max-w-3xl space-y-6">
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Badge tone="violet">Stage 3 · Tree-sitter AST Parsing &amp; Code Chunking</Badge>
              <Badge tone="cyan">Advanced RAG · Hybrid Retrieval · Graph Analysis</Badge>
            </div>

            <h1 className="font-heading text-4xl font-bold tracking-tight text-white sm:text-6xl sm:leading-[1.08]">
              Understand Any Codebase with{" "}
              <span className="bg-gradient-to-r from-violet-300 via-indigo-200 to-cyan-300 bg-clip-text text-transparent">
                Grounded AI &amp; Dependency Graphs
              </span>
            </h1>

            <p className="mx-auto max-w-2xl text-base leading-relaxed text-slate-300 sm:text-lg">
              RepoMind combines Tree-sitter AST parsing, PostgreSQL{" "}
              <code className="font-mono text-sm text-cyan-200">pgvector</code>,
              versioned{" "}
              <code className="font-mono text-sm text-cyan-200">bm25s</code>,
              Cross-Encoder reranking, and NetworkX graph analysis to deliver
              cited answers, architecture exploration, and measurable RAG
              evaluation.
            </p>

            <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
              <a
                href="#connectivity"
                className="inline-flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-cyan-500 px-6 text-sm font-semibold text-slate-950 shadow-lg shadow-violet-500/25 transition-all hover:brightness-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
              >
                Verify Live Connectivity
                <ArrowDown className="h-4 w-4" aria-hidden="true" />
              </a>
              <a
                href="#pipeline"
                className="inline-flex h-11 items-center gap-2 rounded-xl border border-white/15 bg-white/[0.05] px-6 text-sm font-medium text-slate-100 backdrop-blur-md transition-colors hover:bg-white/[0.1] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
              >
                Explore 6-Step RAG Pipeline
              </a>
            </div>
          </div>

          <div className="mx-auto mt-12 grid max-w-4xl gap-3 sm:grid-cols-4">
            {[
              { label: "Embedding Model", value: "bge-small-en-v1.5 (384d)" },
              { label: "Primary Lexical", value: "Versioned bm25s" },
              { label: "Default LLM", value: "Gemini + OpenAI / Ollama" },
              { label: "AST Languages", value: "Python · JS · TypeScript" },
            ].map((item) => (
              <GlassCard key={item.label} className="px-4 py-3.5 text-left">
                <p className="text-[11px] uppercase tracking-wider text-slate-400">
                  {item.label}
                </p>
                <p className="mt-1 font-mono text-xs font-medium text-slate-100">
                  {item.value}
                </p>
              </GlassCard>
            ))}
          </div>
        </section>

        {/* Live Frontend-Backend Connectivity Section */}
        <section id="connectivity" className="scroll-mt-24 space-y-4">
          <div className="space-y-1">
            <p className="font-mono text-xs uppercase tracking-wider text-cyan-300">
              End-to-End Foundation Test
            </p>
            <h2 className="font-heading text-2xl font-semibold text-white sm:text-3xl">
              Frontend ↔ FastAPI ↔ PostgreSQL · pgvector · Redis · Celery
            </h2>
          </div>
          <SystemStatusPanel />
        </section>

        {/* Interactive RAG Pipeline Explorer */}
        <section id="pipeline" className="scroll-mt-24 space-y-6">
          <div className="max-w-2xl space-y-2">
            <p className="font-mono text-xs uppercase tracking-wider text-violet-300">
              Beginner-Friendly Architecture Walkthrough
            </p>
            <h2 className="font-heading text-2xl font-semibold text-white sm:text-3xl">
              How RepoMind&apos;s Advanced RAG Pipeline Works
            </h2>
            <p className="text-sm leading-relaxed text-slate-400 sm:text-base">
              Select any stage below to inspect what it does, why naive RAG fails
              without it, and what artifacts it produces.
            </p>
          </div>
          <PipelineExplorer />
        </section>

        {/* Core Capabilities Grid */}
        <section id="capabilities" className="scroll-mt-24 space-y-6">
          <div className="max-w-2xl space-y-2">
            <p className="font-mono text-xs uppercase tracking-wider text-cyan-300">
              Platform Architecture
            </p>
            <h2 className="font-heading text-2xl font-semibold text-white sm:text-3xl">
              Built for Codebase Accuracy, Security &amp; Measurable Quality
            </h2>
          </div>

          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {CORE_CAPABILITIES.map((cap) => {
              const Icon = cap.icon;
              return (
                <GlassCard
                  key={cap.title}
                  className="flex flex-col justify-between gap-4 p-6 transition-colors hover:border-white/20"
                >
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="flex h-10 w-10 items-center justify-center rounded-xl border border-violet-400/25 bg-violet-500/15 text-violet-200">
                        <Icon className="h-5 w-5" aria-hidden="true" />
                      </span>
                      <Badge tone="neutral">{cap.tag}</Badge>
                    </div>
                    <h3 className="font-heading text-lg font-semibold text-white">
                      {cap.title}
                    </h3>
                    <p className="text-sm leading-relaxed text-slate-300">
                      {cap.description}
                    </p>
                  </div>
                </GlassCard>
              );
            })}
          </div>
        </section>

        {/* Stage-by-Stage Roadmap */}
        <section id="roadmap" className="scroll-mt-24 space-y-6">
          <div className="max-w-2xl space-y-2">
            <p className="font-mono text-xs uppercase tracking-wider text-violet-300">
              Incremental Delivery
            </p>
            <h2 className="font-heading text-2xl font-semibold text-white sm:text-3xl">
              10-Stage Engineering Roadmap
            </h2>
          </div>

          <GlassCard className="p-6">
            <div className="grid gap-3 sm:grid-cols-2">
              {ROADMAP_STAGES.map((item) => (
                <div
                  key={item.stage}
                  className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3"
                >
                  <div className="min-w-0">
                    <span className="font-mono text-xs text-cyan-300">
                      {item.stage}
                    </span>
                    <p className="truncate text-sm font-medium text-slate-100">
                      {item.title}
                    </p>
                  </div>
                  <Badge
                    tone={
                      item.status === "Done"
                        ? "cyan"
                        : item.status === "Active"
                          ? "emerald"
                          : "neutral"
                    }
                  >
                    {item.status}
                  </Badge>
                </div>
              ))}
            </div>
          </GlassCard>
        </section>
      </main>

      <footer className="border-t border-white/10 bg-[#070B14]/80 py-8">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-4 text-xs text-slate-400 sm:flex-row sm:px-6">
          <p>
            RepoMind · Stage 0 Foundation (PostgreSQL 16 + pgvector · Redis 7 ·
            FastAPI · Celery · Next.js)
          </p>
          <p className="font-mono text-slate-500">
            No ML models downloaded in Stage 0 · Laptop-safe defaults active
          </p>
        </div>
      </footer>
    </div>
  );
}
