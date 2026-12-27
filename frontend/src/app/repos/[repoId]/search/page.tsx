"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Check,
  ChevronRight,
  Clock,
  Code2,
  Columns3,
  Copy,
  Cpu,
  Database,
  ExternalLink,
  Filter,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  fetchIndexingStatus,
  fetchRepositoryDetail,
  searchRepositoryCode,
  startRepositoryIndexing,
  subscribeToJobEvents,
} from "@/lib/api";
import type { IndexingStatusResponse } from "@/types/indexing";
import type {
  RetrievalMode,
  RetrievalResponse,
  RetrievedCodeChunk,
} from "@/types/search";
import {
  TERMINAL_JOB_STATES,
  type JobProgressEvent,
  type RepositoryDetailResponse,
} from "@/types/repository";

type PlaygroundMode = RetrievalMode | "compare";

interface CompareSnapshot {
  vector: RetrievalResponse;
  bm25: RetrievalResponse;
  hybrid: RetrievalResponse;
}

const MODE_LABELS: { id: PlaygroundMode; label: string; desc: string }[] = [
  { id: "hybrid_reranked", label: "Hybrid + Rerank", desc: "pgvector + BM25S + RRF + Cross-Encoder" },
  { id: "hybrid", label: "Hybrid (RRF)", desc: "pgvector + BM25S fused with RRF" },
  { id: "vector", label: "Vector Only", desc: "384d cosine similarity (pgvector)" },
  { id: "bm25", label: "BM25S Only", desc: "Code-aware exact & lexical search" },
  { id: "compare", label: "Compare 3-Way", desc: "Vector vs BM25S vs Hybrid side-by-side" },
];

function formatScore(val: number | null | undefined, digits = 3): string {
  if (val === null || val === undefined) return "—";
  return val.toFixed(digits);
}

function ResultCard({
  repoId,
  item,
  compact = false,
}: {
  repoId: string;
  item: RetrievedCodeChunk;
  compact?: boolean;
}) {
  const [copiedId, setCopiedId] = useState<"code" | "cite" | null>(null);

  const handleCopy = async (kind: "code" | "cite") => {
    const text =
      kind === "cite"
        ? `${item.citation_location}\n\`\`\`${item.language}\n${item.content}\n\`\`\``
        : item.content;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(kind);
      setTimeout(() => setCopiedId(null), 1500);
    } catch {
      // Clipboard API unavailable
    }
  };

  const codeLines = item.content.split("\n");
  const previewLines = compact ? codeLines.slice(0, 14) : codeLines.slice(0, 28);

  return (
    <GlassCard className="overflow-hidden border-white/10 p-0">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-white/[0.03] px-4 py-2.5">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-violet-500/25 px-1.5 font-mono text-[11px] font-semibold tabular-nums text-violet-200">
              #{item.rank}
            </span>
            <span className="truncate font-mono text-xs font-semibold text-white">
              {item.file_path}
            </span>
            <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
              L{item.start_line}–L{item.end_line}
            </span>
            <span className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              {item.chunk_type}
            </span>
            <span className="font-mono text-[10px] text-slate-400">
              {item.language} · ~{item.token_count} tok
            </span>
          </div>
          {item.symbol_name ? (
            <p className="truncate font-mono text-[11px] text-cyan-300/90">
              {item.parent_symbol
                ? `${item.parent_symbol}.${item.symbol_name}`
                : item.symbol_name}
            </p>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleCopy("cite")}
            className="h-7 px-2 text-[11px] text-slate-300 hover:text-white"
          >
            {copiedId === "cite" ? (
              <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
            ) : (
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Cite
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleCopy("code")}
            className="h-7 px-2 text-[11px] text-slate-300 hover:text-white"
          >
            {copiedId === "code" ? (
              <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
            ) : (
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Copy
          </Button>
          <Link
            href={`/repos/${repoId}/explorer?fileId=${item.file_id}&startLine=${item.start_line}&endLine=${item.end_line}`}
            className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/15 bg-white/[0.04] px-2 text-[11px] text-cyan-200 hover:bg-cyan-500/15"
          >
            Open
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {/* Score Breakdown Strip */}
      <div className="flex flex-wrap items-center gap-2 border-b border-white/5 bg-black/25 px-4 py-1.5 font-mono text-[10px]">
        {item.retrieval_sources.map((src) => (
          <span
            key={src}
            className="rounded bg-white/[0.08] px-1.5 py-0.5 uppercase text-[9px] text-slate-200"
          >
            {src}
          </span>
        ))}
        <span className="text-slate-400">
          Dense:{" "}
          <strong className="text-cyan-200">
            {formatScore(item.dense_score, 4)}
          </strong>
          {item.vector_rank ? ` (#${item.vector_rank})` : ""}
        </span>
        <span className="text-slate-600">·</span>
        <span className="text-slate-400">
          BM25S:{" "}
          <strong className="text-violet-200">
            {formatScore(item.bm25_score, 3)}
          </strong>
          {item.bm25_rank ? ` (#${item.bm25_rank})` : ""}
        </span>
        <span className="text-slate-600">·</span>
        <span className="text-slate-400">
          RRF:{" "}
          <strong className="text-emerald-200">
            {formatScore(item.rrf_score, 5)}
          </strong>
        </span>
        {item.rerank_score !== null ? (
          <>
            <span className="text-slate-600">·</span>
            <span className="text-slate-400">
              Rerank:{" "}
              <strong className="text-amber-200">
                {formatScore(item.rerank_score, 3)}
              </strong>
            </span>
          </>
        ) : null}
        {item.contains_redacted_secrets ? (
          <Badge tone="amber" className="ml-auto text-[10px]">
            Secrets Redacted
          </Badge>
        ) : null}
      </div>

      {/* 1-based line-numbered code preview */}
      <div className="max-h-72 overflow-auto bg-[#060A13] p-3 font-mono text-[11px] leading-relaxed">
        {previewLines.map((line, i) => (
          <div key={i} className="flex gap-3">
            <span className="w-9 shrink-0 select-none text-right text-slate-600">
              {item.start_line + i}
            </span>
            <span className="whitespace-pre text-slate-200">{line || " "}</span>
          </div>
        ))}
        {codeLines.length > previewLines.length ? (
          <p className="mt-2 pl-12 text-[10px] text-slate-500">
            … {codeLines.length - previewLines.length} more lines (click Open to inspect full file)
          </p>
        ) : null}
      </div>
    </GlassCard>
  );
}

function SearchPlaygroundContent() {
  const params = useParams<{ repoId: string }>();
  const { workspaces } = useAuth();
  const repoId = params.repoId;

  const [repo, setRepo] = useState<RepositoryDetailResponse | null>(null);
  const [indexStatus, setIndexStatus] = useState<IndexingStatusResponse | null>(null);
  const [loadingRepo, setLoadingRepo] = useState(true);
  const [startingIndex, setStartingIndex] = useState(false);
  const [liveEvent, setLiveEvent] = useState<JobProgressEvent | null>(null);

  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<PlaygroundMode>("hybrid_reranked");
  const [rerankerEnabled, setRerankerEnabled] = useState(true);
  const [topK, setTopK] = useState(5);
  const [languageFilter, setLanguageFilter] = useState("");
  const [pathPrefix, setPathPrefix] = useState("");

  const [searching, setSearching] = useState(false);
  const [singleResult, setSingleResult] = useState<RetrievalResponse | null>(null);
  const [compareResult, setCompareResult] = useState<CompareSnapshot | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    setLoadingRepo(true);
    setErrorBanner(null);
    try {
      const [repoData, statusData] = await Promise.all([
        fetchRepositoryDetail(repoId),
        fetchIndexingStatus(repoId),
      ]);
      setRepo(repoData);
      setIndexStatus(statusData);
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load repository indexing status."
      );
    } finally {
      setLoadingRepo(false);
    }
  }, [repoId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const activeIndexJobId =
    indexStatus?.latest_indexing_job &&
    !TERMINAL_JOB_STATES.has(indexStatus.latest_indexing_job.state)
      ? indexStatus.latest_indexing_job.id
      : null;

  useEffect(() => {
    if (!activeIndexJobId) {
      setLiveEvent(null);
      return;
    }
    return subscribeToJobEvents(activeIndexJobId, {
      onEvent: (evt) => setLiveEvent(evt),
      onDone: () => void loadOverview(),
    });
  }, [activeIndexJobId, loadOverview]);

  const workspaceRole = useMemo(() => {
    if (!repo) return "viewer";
    return workspaces.find((w) => w.id === repo.workspace_id)?.role ?? "viewer";
  }, [repo, workspaces]);

  const canIndex = workspaceRole !== "viewer";
  const languages = useMemo(
    () => Object.keys(repo?.language_stats || {}).sort(),
    [repo?.language_stats]
  );

  const handleStartIndexing = async (forceRebuild = false) => {
    setErrorBanner(null);
    setStartingIndex(true);
    try {
      await startRepositoryIndexing(repoId, { force_rebuild: forceRebuild });
      await loadOverview();
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Failed to start embedding & BM25 indexing job."
      );
    } finally {
      setStartingIndex(false);
    }
  };

  const handleRunSearch = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const cleaned = query.trim();
    if (!cleaned) {
      setErrorBanner("Enter a natural-language question or exact symbol name to search.");
      return;
    }

    setErrorBanner(null);
    setSearching(true);
    const filters = {
      languages: languageFilter ? [languageFilter] : [],
      path_prefix: pathPrefix.trim() || null,
    };

    try {
      if (mode === "compare") {
        const [vectorRes, bm25Res, hybridRes] = await Promise.all([
          searchRepositoryCode(repoId, {
            query: cleaned,
            mode: "vector",
            top_k: topK,
            filters,
          }),
          searchRepositoryCode(repoId, {
            query: cleaned,
            mode: "bm25",
            top_k: topK,
            filters,
          }),
          searchRepositoryCode(repoId, {
            query: cleaned,
            mode: rerankerEnabled ? "hybrid_reranked" : "hybrid",
            enable_reranker: rerankerEnabled,
            top_k: topK,
            filters,
          }),
        ]);
        setSingleResult(null);
        setCompareResult({ vector: vectorRes, bm25: bm25Res, hybrid: hybridRes });
      } else {
        const res = await searchRepositoryCode(repoId, {
          query: cleaned,
          mode,
          top_k: topK,
          enable_reranker:
            mode === "hybrid" || mode === "hybrid_reranked" ? rerankerEnabled : false,
          filters,
        });
        setCompareResult(null);
        setSingleResult(res);
      }
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Search failed. Ensure the repository has been indexed."
      );
    } finally {
      setSearching(false);
    }
  };

  const statusTone =
    indexStatus?.repository_status === "ready" && !indexStatus.reindex_required
      ? "emerald"
      : indexStatus?.repository_status === "indexing"
        ? "cyan"
        : indexStatus?.reindex_required
          ? "amber"
          : indexStatus?.repository_status === "failed"
            ? "rose"
            : "violet";

  return (
    <AppShell>
      <div className="space-y-5">
        {/* Header & Action Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Link
              href={`/repos/${repoId}`}
              className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-cyan-200"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              {repo?.name ?? "Repository"}
            </Link>
            <ChevronRight className="h-3.5 w-3.5 text-slate-600" aria-hidden="true" />
            <span className="font-heading text-sm font-semibold text-white">
              Hybrid Search Playground
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {indexStatus ? (
              <Badge tone={statusTone}>
                {activeIndexJobId ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : null}
                {(
                  liveEvent?.state ??
                  (indexStatus.reindex_required
                    ? "reindex_required"
                    : indexStatus.repository_status)
                ).replaceAll("_", " ")}
              </Badge>
            ) : null}

            <Link
              href={`/repos/${repoId}/explorer`}
              className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-3 text-xs text-slate-200 hover:bg-white/[0.08]"
            >
              <Code2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
              Explorer
            </Link>

            {canIndex ? (
              <>
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={
                    startingIndex ||
                    Boolean(activeIndexJobId) ||
                    !indexStatus?.chunk_index_version
                  }
                  onClick={() => void handleStartIndexing(false)}
                  className="h-8"
                >
                  {startingIndex || activeIndexJobId ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {indexStatus?.vector_index_version ? "Update Index" : "Build Search Index"}
                </Button>
                {indexStatus?.vector_index_version ? (
                  <Button
                    type="button"
                    variant="glass"
                    size="sm"
                    disabled={startingIndex || Boolean(activeIndexJobId)}
                    onClick={() => void handleStartIndexing(true)}
                    className="h-8"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    Force Rebuild
                  </Button>
                ) : null}
              </>
            ) : null}
          </div>
        </div>

        {/* Version Management Telemetry Cards */}
        {indexStatus ? (
          <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-6">
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Embedding Model
              </p>
              <p className="mt-0.5 truncate font-mono text-xs font-semibold text-cyan-200">
                {indexStatus.embedding_model ?? indexStatus.configured_embedding_model}
              </p>
              <p className="font-mono text-[10px] text-slate-500">
                {indexStatus.embedding_dim ?? indexStatus.configured_embedding_dim}d ·{" "}
                {indexStatus.embedding_model_version ??
                  indexStatus.configured_embedding_model_version}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Embedded Chunks
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-emerald-200">
                {indexStatus.embedded_chunk_count} / {indexStatus.chunk_count}
              </p>
              <p className="font-mono text-[10px] text-slate-500">
                pgvector HNSW cosine
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Chunk Version
              </p>
              <p className="mt-0.5 truncate font-mono text-xs text-slate-200">
                {indexStatus.chunk_index_version ?? "Not parsed"}
              </p>
              <p className="truncate font-mono text-[10px] text-slate-500">
                commit {indexStatus.commit_sha ? indexStatus.commit_sha.slice(0, 10) : "zip"}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Vector Version
              </p>
              <p className="mt-0.5 truncate font-mono text-xs text-violet-200">
                {indexStatus.vector_index_version ?? "Pending"}
              </p>
              <p className="font-mono text-[10px] text-slate-500">
                {indexStatus.metadata
                  ? `${indexStatus.metadata.chunks_reused} reused`
                  : "dedup enabled"}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                BM25S Version
              </p>
              <p className="mt-0.5 truncate font-mono text-xs text-cyan-200">
                {indexStatus.bm25_index_version ?? "Pending"}
              </p>
              <p className="font-mono text-[10px] text-slate-500">
                tokenizer{" "}
                {String(indexStatus.bm25_tokenizer_config?.version ?? "code-v1")}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Cross-Encoder
              </p>
              <p className="mt-0.5 truncate font-mono text-xs text-amber-200">
                {String(indexStatus.reranker_config?.model ?? "ms-marco-MiniLM-L-6-v2")}
              </p>
              <p className="font-mono text-[10px] text-slate-500">
                configurable toggle
              </p>
            </GlassCard>
          </div>
        ) : null}

        {/* Reindex Required Warning */}
        {indexStatus?.reindex_required && !activeIndexJobId ? (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-400/30 bg-amber-500/10 p-3.5 text-xs text-amber-100"
          >
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
              <span>{indexStatus.reindex_reason}</span>
            </div>
            {canIndex ? (
              <Button
                type="button"
                variant="glass"
                size="sm"
                onClick={() => void handleStartIndexing(false)}
                className="h-7 border-amber-300/40 text-amber-100"
              >
                Build Index Now
              </Button>
            ) : null}
          </div>
        ) : null}

        {/* Live Indexing Progress Bar */}
        {activeIndexJobId ? (
          <GlassCard className="space-y-2 border-cyan-400/25 p-4">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-cyan-200">
                {liveEvent?.message ||
                  "Generating 384d embeddings and building versioned bm25s index..."}
              </span>
              <span className="font-mono text-cyan-300">
                {liveEvent?.progress_pct ??
                  indexStatus?.latest_indexing_job?.progress_pct ??
                  0}
                %
              </span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-white/10">
              <div
                className="h-full rounded-full bg-gradient-to-r from-violet-500 to-cyan-400 transition-all duration-300"
                style={{
                  width: `${Math.max(
                    8,
                    liveEvent?.progress_pct ??
                      indexStatus?.latest_indexing_job?.progress_pct ??
                      0
                  )}%`,
                }}
              />
            </div>
          </GlassCard>
        ) : null}

        {errorBanner ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorBanner}</span>
          </div>
        ) : null}

        {/* Search Input & Strategy Controls */}
        <GlassCard className="space-y-4 p-5">
          <form onSubmit={(e) => void handleRunSearch(e)} className="space-y-4">
            <div className="flex flex-col gap-2.5 sm:flex-row">
              <div className="relative flex-1">
                <Search
                  className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
                  aria-hidden="true"
                />
                <Input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Ask in natural language or enter an exact function/class name (e.g., rotate_refresh_token)..."
                  className="h-11 pl-10 text-sm"
                />
              </div>
              <Button
                type="submit"
                variant="primary"
                disabled={searching || loadingRepo}
                className="h-11 px-6"
              >
                {searching ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                )}
                {searching ? "Searching..." : "Run Search"}
              </Button>
            </div>

            {/* Strategy Selector Pills */}
            <div className="grid gap-2 sm:grid-cols-5">
              {MODE_LABELS.map((item) => {
                const active = mode === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setMode(item.id);
                      if (item.id === "hybrid_reranked") setRerankerEnabled(true);
                      if (item.id === "hybrid") setRerankerEnabled(false);
                    }}
                    className={`rounded-xl border px-3 py-2 text-left transition-colors cursor-pointer ${
                      active
                        ? "border-cyan-400/45 bg-cyan-500/15 text-white"
                        : "border-white/10 bg-white/[0.02] text-slate-300 hover:border-white/20 hover:bg-white/[0.05]"
                    }`}
                  >
                    <div className="flex items-center gap-1.5 text-xs font-semibold">
                      {item.id === "compare" ? (
                        <Columns3 className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
                      ) : item.id === "vector" ? (
                        <Database className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                      ) : item.id === "bm25" ? (
                        <Layers className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
                      ) : (
                        <Cpu className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                      )}
                      {item.label}
                    </div>
                    <p className="mt-0.5 text-[10px] text-slate-400">{item.desc}</p>
                  </button>
                );
              })}
            </div>

            {/* Metadata Filters & Reranker Toggle */}
            <div className="flex flex-wrap items-center gap-3 border-t border-white/10 pt-3 text-xs">
              <span className="inline-flex items-center gap-1 font-medium text-slate-400">
                <Filter className="h-3.5 w-3.5" aria-hidden="true" />
                Filters:
              </span>

              <select
                aria-label="Filter by language"
                value={languageFilter}
                onChange={(e) => setLanguageFilter(e.target.value)}
                className="h-8 rounded-lg border border-white/15 bg-[#0A1020] px-2.5 text-xs text-slate-200 focus:border-cyan-400/50 focus:outline-none"
              >
                <option value="">All languages</option>
                {languages.map((lang) => (
                  <option key={lang} value={lang}>
                    {lang}
                  </option>
                ))}
              </select>

              <Input
                value={pathPrefix}
                onChange={(e) => setPathPrefix(e.target.value)}
                placeholder="Path prefix (e.g., src/auth/)"
                className="h-8 w-52 text-xs"
              />

              <select
                aria-label="Top K results"
                value={topK}
                onChange={(e) => setTopK(Number(e.target.value))}
                className="h-8 rounded-lg border border-white/15 bg-[#0A1020] px-2.5 text-xs text-slate-200 focus:border-cyan-400/50 focus:outline-none"
              >
                {[3, 5, 10, 15].map((k) => (
                  <option key={k} value={k}>
                    Top {k}
                  </option>
                ))}
              </select>

              <label className="ml-auto inline-flex items-center gap-2 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-xs text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={rerankerEnabled}
                  disabled={mode === "vector" || mode === "bm25"}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setRerankerEnabled(checked);
                    if (mode === "hybrid" && checked) setMode("hybrid_reranked");
                    if (mode === "hybrid_reranked" && !checked) setMode("hybrid");
                  }}
                  className="accent-cyan-400"
                />
                Cross-Encoder Reranker
              </label>
            </div>
          </form>
        </GlassCard>

        {/* Single-Mode Results */}
        {singleResult ? (
          <div className="space-y-4">
            <GlassCard className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="cyan">
                  Mode: {singleResult.effective_mode.replaceAll("_", " ")}
                </Badge>
                <span className="font-mono text-slate-300">
                  {singleResult.results.length} results (from{" "}
                  {singleResult.candidate_count} candidates)
                </span>
                {singleResult.reranker_applied ? (
                  <Badge tone="amber">Reranker Applied</Badge>
                ) : null}
              </div>

              <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                <span className="inline-flex items-center gap-1 text-emerald-300">
                  <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                  Total {singleResult.latency_ms.toFixed(1)} ms
                </span>
                <span>embed {singleResult.timings_ms.embed_ms.toFixed(1)}ms</span>
                <span>vec {singleResult.timings_ms.vector_ms.toFixed(1)}ms</span>
                <span>bm25 {singleResult.timings_ms.bm25_ms.toFixed(1)}ms</span>
                <span>rerank {singleResult.timings_ms.rerank_ms.toFixed(1)}ms</span>
              </div>
            </GlassCard>

            {singleResult.warnings.length > 0 ? (
              <div className="rounded-xl border border-amber-400/25 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
                {singleResult.warnings.join(" ")}
              </div>
            ) : null}

            {singleResult.results.length === 0 ? (
              <GlassCard className="p-8 text-center text-sm text-slate-400">
                No matching chunks found for this query and filter combination.
              </GlassCard>
            ) : (
              <div className="space-y-3">
                {singleResult.results.map((item) => (
                  <ResultCard key={item.chunk_id} repoId={repoId} item={item} />
                ))}
              </div>
            )}
          </div>
        ) : null}

        {/* 3-Way Comparison Results */}
        {compareResult ? (
          <div className="grid gap-4 xl:grid-cols-3">
            {(
              [
                { key: "vector", title: "Vector Only (pgvector)", data: compareResult.vector },
                { key: "bm25", title: "BM25S Lexical Only", data: compareResult.bm25 },
                {
                  key: "hybrid",
                  title: rerankerEnabled
                    ? "Hybrid RRF + Reranker"
                    : "Hybrid RRF (No Reranker)",
                  data: compareResult.hybrid,
                },
              ] as const
            ).map((col) => (
              <div key={col.key} className="space-y-3">
                <GlassCard className="flex items-center justify-between px-4 py-2.5">
                  <span className="font-heading text-xs font-semibold text-white">
                    {col.title}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-300">
                    {col.data.latency_ms.toFixed(1)} ms ·{" "}
                    {col.data.results.length} hits
                  </span>
                </GlassCard>
                {col.data.results.length === 0 ? (
                  <GlassCard className="p-6 text-center text-xs text-slate-400">
                    No results
                  </GlassCard>
                ) : (
                  col.data.results.map((item) => (
                    <ResultCard
                      key={`${col.key}:${item.chunk_id}`}
                      repoId={repoId}
                      item={item}
                      compact
                    />
                  ))
                )}
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </AppShell>
  );
}

export default function RepositorySearchPlaygroundPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
          Loading Hybrid Search Playground...
        </div>
      }
    >
      <SearchPlaygroundContent />
    </Suspense>
  );
}
