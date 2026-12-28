import {
  Activity,
  BarChart3,
  GitBranch,
  Layers,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { PipelineExplorer } from "@/components/landing/pipeline-explorer";
import { SystemStatusPanel } from "@/components/landing/system-status-panel";
import { VideoHero } from "@/components/landing/video-hero";
import { Badge } from "@/components/ui/badge";
import { GlassCard } from "@/components/ui/card";

const CORE_CAPABILITIES = [
  {
    title: "AST-Aware Code Parsing",
    description:
      "Tree-sitter parses Python, JavaScript, and TypeScript into whole functions, classes, and imports with exact source line coordinates.",
    tag: "Stage 3 · Live",
    icon: Terminal,
  },
  {
    title: "Hybrid Retrieval + Graph Context",
    description:
      "Combines PostgreSQL pgvector (384d), atomically versioned bm25s, Reciprocal Rank Fusion, Cross-Encoder reranking, and NetworkX graph expansion.",
    tag: "Stages 4–6 · Live",
    icon: Layers,
  },
  {
    title: "Architecture & Change-Impact Graphs",
    description:
      "Interactive React Flow architecture maps and reverse-dependency change-impact analysis with honest static_verified, inferred, and unresolved labels.",
    tag: "Stages 6–7 · Live",
    icon: GitBranch,
  },
  {
    title: "Grounded AI Chat & Source Citations",
    description:
      "Provider-independent Gemini, OpenAI, and Ollama streaming over SSE with verified [E1] citations linking directly to exact source lines.",
    tag: "Stage 5 · Live",
    icon: BarChart3,
  },
  {
    title: "Security-First Workspace Isolation",
    description:
      "Argon2id auth, HttpOnly cookies, CSRF protection, workspace RBAC, Zip-Slip/SSRF guards, and pre-LLM secret redaction.",
    tag: "Stages 1–2 · Live",
    icon: ShieldCheck,
  },
  {
    title: "Durable Celery Workers & CI Verified",
    description:
      "Celery workers execute ingestion, parsing, indexing, graph builds, and impact analysis asynchronously over Redis 7 and PostgreSQL 16.",
    tag: "Stage 6.5 · Live",
    icon: Activity,
  },
];

const ROADMAP_STAGES = [
  { stage: "Stage 0", title: "Foundation & Docker Setup", status: "Done" },
  { stage: "Stage 1", title: "Auth, HttpOnly Cookies, CSRF & Workspaces", status: "Done" },
  { stage: "Stage 2", title: "GitHub/ZIP Ingestion, Secret Scan & Dashboard", status: "Done" },
  { stage: "Stage 3", title: "Tree-sitter Parsing & AST Chunking", status: "Done" },
  { stage: "Stage 4", title: "BGE Embeddings, pgvector, BM25S, RRF & Rerank", status: "Done" },
  { stage: "Stage 5", title: "Gemini/OpenAI/Ollama Chat, Citations & SSE Runs", status: "Done" },
  { stage: "Stage 6", title: "NetworkX Dependency Graph & Graph-Enhanced RAG", status: "Done" },
  { stage: "Stage 7", title: "Advanced Change-Impact Analysis & Test Discovery", status: "Done" },
  { stage: "Stage 8", title: "10-Metric RAG Evaluation Dashboard & Launch", status: "Planned" },
];

export default function LandingPage() {
  return (
    <div className="relative min-h-screen overflow-x-clip">
      {/* Full-Bleed Single-Viewport Video Hero */}
      <VideoHero />

      <main className="relative z-10 mx-auto max-w-6xl space-y-24 px-4 pb-24 pt-16 sm:px-6 sm:pt-20">

        {/* Live Frontend-Backend Connectivity Section */}
        <section id="connectivity" className="scroll-mt-24 space-y-4">
          <div className="space-y-1.5">
            <p className="font-mono text-xs font-medium tracking-[0.06em] text-cyan-300">
              End-to-End Foundation Test
            </p>
            <h2 className="font-display text-2xl font-normal tracking-[-0.02em] text-white sm:text-4xl">
              Frontend ↔ FastAPI ↔ PostgreSQL · pgvector · Redis · Celery
            </h2>
          </div>
          <SystemStatusPanel />
        </section>

        {/* Interactive RAG Pipeline Explorer */}
        <section id="pipeline" className="scroll-mt-24 space-y-6">
          <div className="max-w-2xl space-y-2">
            <p className="font-mono text-xs font-medium tracking-[0.06em] text-violet-300">
              Interactive Architecture Walkthrough
            </p>
            <h2 className="font-display text-3xl font-normal tracking-[-0.02em] text-white sm:text-4xl">
              How RepoMind&apos;s <span className="italic">Advanced RAG</span> Pipeline Works
            </h2>
            <p className="max-w-[58ch] text-sm leading-[1.65] text-slate-400 sm:text-base">
              Select any stage below to inspect what it does, why naive RAG fails
              without it, and what artifacts it produces.
            </p>
          </div>
          <PipelineExplorer />
        </section>

        {/* Core Capabilities Grid */}
        <section id="capabilities" className="scroll-mt-24 space-y-6">
          <div className="max-w-2xl space-y-2">
            <p className="font-mono text-xs font-medium tracking-[0.06em] text-cyan-300">
              Platform Architecture
            </p>
            <h2 className="font-display text-3xl font-normal tracking-[-0.02em] text-white sm:text-4xl">
              Built for Codebase Accuracy, Security &amp;{" "}
              <span className="italic">Measurable Quality</span>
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
                    <h3 className="font-heading text-[17px] font-medium tracking-[-0.015em] text-white">
                      {cap.title}
                    </h3>
                    <p className="text-sm leading-[1.65] text-slate-300">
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
            <p className="font-mono text-xs font-medium tracking-[0.06em] text-violet-300">
              Incremental Delivery
            </p>
            <h2 className="font-display text-3xl font-normal tracking-[-0.02em] text-white sm:text-4xl">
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

      <footer className="relative z-10 border-t border-white/10 bg-[#070B14]/70 py-8 backdrop-blur-xl">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-4 text-center text-xs text-slate-400 sm:flex-row sm:px-6 sm:text-left">
          <p>
            RepoMind v1.0 · PostgreSQL 16 + pgvector · Redis 7 · FastAPI ·
            Celery · Next.js
          </p>
          <p className="font-mono text-slate-500">
            Tree-sitter · BGE-small-en-v1.5 · bm25s · NetworkX · Gemini
          </p>
        </div>
      </footer>
    </div>
  );
}
