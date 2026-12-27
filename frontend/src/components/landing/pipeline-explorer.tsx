"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Braces,
  Database,
  GitFork,
  Layers,
  MessageSquareCode,
  SlidersHorizontal,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { GlassCard } from "@/components/ui/card";
import { cn } from "@/lib/utils";

interface PipelineStage {
  id: string;
  step: string;
  title: string;
  tech: string;
  summary: string;
  beginnerNote: string;
  outputs: string[];
  icon: typeof Braces;
}

const PIPELINE_STAGES: PipelineStage[] = [
  {
    id: "parse",
    step: "01",
    title: "Tree-sitter AST Parsing",
    tech: "Python · JavaScript · TypeScript",
    summary:
      "Parses source files into real syntax trees after secret scanning and redaction, keeping every function, class, import, and line range intact.",
    beginnerNote:
      "Unlike naive text splitters that slice functions in half, Tree-sitter understands code structure so citations always map to exact line numbers.",
    outputs: ["Functions & Methods", "Class Hierarchies", "Imports & Call Sites", "Secret Redaction"],
    icon: Braces,
  },
  {
    id: "index",
    step: "02",
    title: "Dual Indexing (Dense + Lexical)",
    tech: "pgvector (384d) + bm25s",
    summary:
      "Generates 384-dim BAAI/bge-small-en-v1.5 vectors in PostgreSQL pgvector alongside an atomically versioned bm25s lexical index with code-aware tokenization.",
    beginnerNote:
      "Vector search understands concepts ('password verification'), while bm25s finds exact identifiers like rotate_refresh_token.",
    outputs: ["HNSW Cosine Index", "camelCase / snake_case BM25", "Commit-Versioned Manifest"],
    icon: Database,
  },
  {
    id: "fuse",
    step: "03",
    title: "Hybrid Retrieval & RRF",
    tech: "Reciprocal Rank Fusion",
    summary:
      "Applies repository, branch, language, and file metadata filters, then merges the top 30 dense and top 30 bm25s results using rank-based fusion.",
    beginnerNote:
      "RRF combines two different scoring scales reliably—snippets ranked high by both semantic meaning and exact keywords rise to the top.",
    outputs: ["Metadata Filtering", "Rank Fusion (k=60)", "Top-20 Candidate Pool"],
    icon: Layers,
  },
  {
    id: "rerank",
    step: "04",
    title: "Cross-Encoder Reranking",
    tech: "ms-marco-MiniLM-L-6-v2",
    summary:
      "Scores each (question, code chunk) pair jointly to filter out noisy look-alikes and promote the highest-precision snippets.",
    beginnerNote:
      "Fast bi-encoders compare vectors independently; a Cross-Encoder reads your question and the candidate code side by side for sharper precision.",
    outputs: ["Joint Query-Code Attention", "Noise Filtering", "High-Precision Top-K"],
    icon: SlidersHorizontal,
  },
  {
    id: "graph",
    step: "05",
    title: "NetworkX Graph Expansion",
    tech: "Static vs. Inferred Edges",
    summary:
      "Expands top reranked chunks with 1-hop structural neighbors (imported definitions, parent classes) while deduplicating overlaps within the token budget.",
    beginnerNote:
      "Every graph edge is labeled static_verified, inferred, or unresolved—never claiming static analysis proves runtime behavior.",
    outputs: ["1-Hop Neighbor Context", "Token Budget Guard", "Change-Impact Ready"],
    icon: GitFork,
  },
  {
    id: "chat",
    step: "06",
    title: "Grounded SSE Streaming",
    tech: "Gemini Default · OpenAI · Ollama",
    summary:
      "Runs durably in a background worker publishing ordered events to Redis Streams, serving reconnectable SSE responses with clickable [1] source citations.",
    beginnerNote:
      "Provider fallback is allowed only before the first token is emitted; mid-stream failures emit clean SSE error events instead of spliced text.",
    outputs: ["Worker + Redis Streams", "Last-Event-ID Reconnect", "Cooperative Cancel"],
    icon: MessageSquareCode,
  },
];

export function PipelineExplorer() {
  const [activeId, setActiveId] = useState<string>(PIPELINE_STAGES[0].id);
  const activeStage =
    PIPELINE_STAGES.find((stage) => stage.id === activeId) ??
    PIPELINE_STAGES[0];
  const ActiveIcon = activeStage.icon;

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      <div
        role="tablist"
        aria-label="RepoMind Advanced RAG pipeline stages"
        className="grid gap-2.5 sm:grid-cols-2 lg:col-span-5 lg:grid-cols-1"
      >
        {PIPELINE_STAGES.map((stage) => {
          const Icon = stage.icon;
          const isSelected = stage.id === activeId;
          return (
            <button
              key={stage.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              aria-controls={`panel-${stage.id}`}
              id={`tab-${stage.id}`}
              onClick={() => setActiveId(stage.id)}
              className={cn(
                "group flex items-center gap-3.5 rounded-xl border px-4 py-3.5 text-left transition-all duration-200 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70",
                isSelected
                  ? "border-violet-400/40 bg-gradient-to-r from-violet-500/20 via-indigo-500/10 to-cyan-500/10 text-white shadow-lg shadow-violet-950/30"
                  : "border-white/10 bg-white/[0.03] text-slate-300 hover:border-white/20 hover:bg-white/[0.06] hover:text-white"
              )}
            >
              <span
                className={cn(
                  "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border font-mono text-xs font-semibold",
                  isSelected
                    ? "border-cyan-400/40 bg-cyan-500/15 text-cyan-200"
                    : "border-white/10 bg-white/[0.04] text-slate-400 group-hover:text-slate-200"
                )}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[11px] text-cyan-300/80">
                    {stage.step}
                  </span>
                  <span className="truncate font-heading text-sm font-medium">
                    {stage.title}
                  </span>
                </div>
                <p className="truncate text-xs text-slate-400">{stage.tech}</p>
              </div>
            </button>
          );
        })}
      </div>

      <GlassCard className="relative overflow-hidden p-6 sm:p-8 lg:col-span-7">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full bg-violet-500/15 blur-3xl"
        />
        <AnimatePresence mode="wait">
          <motion.div
            key={activeStage.id}
            id={`panel-${activeStage.id}`}
            role="tabpanel"
            aria-labelledby={`tab-${activeStage.id}`}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.18 }}
            className="relative flex h-full flex-col justify-between gap-6"
          >
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <Badge tone="cyan">
                  <ActiveIcon className="h-3.5 w-3.5" aria-hidden="true" />
                  Stage {activeStage.step} · {activeStage.tech}
                </Badge>
                <span className="font-mono text-xs text-slate-400">
                  Interactive Architecture Guide
                </span>
              </div>

              <h3 className="font-display text-2xl font-normal tracking-[-0.018em] text-white sm:text-[28px]">
                {activeStage.title}
              </h3>

              <p className="max-w-[60ch] text-sm leading-[1.68] text-slate-200 sm:text-[15px]">
                {activeStage.summary}
              </p>

              <div className="rounded-xl border border-cyan-400/20 bg-cyan-500/[0.06] p-4">
                <p className="mb-1.5 font-mono text-[11px] font-medium tracking-[0.05em] text-cyan-300">
                  Why This Matters · RAG Concept
                </p>
                <p className="text-sm leading-[1.65] text-slate-300">
                  {activeStage.beginnerNote}
                </p>
              </div>
            </div>

            <div>
              <p className="mb-2.5 font-mono text-[11px] font-medium tracking-[0.05em] text-slate-400">
                Key Outputs
              </p>
              <div className="flex flex-wrap gap-2">
                {activeStage.outputs.map((output) => (
                  <Badge key={output} tone="violet">
                    {output}
                  </Badge>
                ))}
              </div>
            </div>
          </motion.div>
        </AnimatePresence>
      </GlassCard>
    </div>
  );
}
