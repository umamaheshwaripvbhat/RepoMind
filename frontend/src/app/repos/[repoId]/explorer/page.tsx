"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Blocks,
  Braces,
  ChevronRight,
  Code2,
  FileCode2,
  GitFork,
  Info,
  Layers,
  Loader2,
  Lock,
  Play,
  Search,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { CodeViewer } from "@/components/explorer/code-viewer";
import { FolderTree } from "@/components/explorer/folder-tree";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  fetchFileChunks,
  fetchFileContent,
  fetchFileImports,
  fetchFileSymbols,
  fetchParsingStatus,
  fetchRepositoryDetail,
  fetchRepositoryFiles,
  fetchSymbolDetail,
  searchRepositorySymbols,
  startRepositoryParsing,
  subscribeToJobEvents,
} from "@/lib/api";
import type {
  CodeChunkItem,
  CodeSymbolDetailResponse,
  CodeSymbolItem,
  FileContentResponse,
  FileImportItem,
  ParsingStatusResponse,
} from "@/types/parsing";
import {
  TERMINAL_JOB_STATES,
  type JobProgressEvent,
  type RepositoryDetailResponse,
  type RepositoryFileItem,
} from "@/types/repository";

type InspectorTab = "symbols" | "chunks" | "metadata";
type LeftMode = "files" | "repo-symbols";

function ExplorerContent() {
  const params = useParams<{ repoId: string }>();
  const searchParams = useSearchParams();
  const { workspaces } = useAuth();

  const repoId = params.repoId;
  const initialFileId = searchParams.get("fileId");
  const initialStartLineParam = Number(searchParams.get("startLine") || "0");
  const initialEndLineParam = Number(searchParams.get("endLine") || "0");
  const initialHighlightRange =
    Number.isInteger(initialStartLineParam) && initialStartLineParam > 0
      ? {
          startLine: initialStartLineParam,
          endLine:
            Number.isInteger(initialEndLineParam) &&
            initialEndLineParam >= initialStartLineParam
              ? initialEndLineParam
              : initialStartLineParam,
        }
      : null;

  const [repo, setRepo] = useState<RepositoryDetailResponse | null>(null);
  const [parsingStatus, setParsingStatus] =
    useState<ParsingStatusResponse | null>(null);
  const [files, setFiles] = useState<RepositoryFileItem[]>([]);
  const [loadingRepo, setLoadingRepo] = useState(true);
  const [startingParse, setStartingParse] = useState(false);
  const [liveEvent, setLiveEvent] = useState<JobProgressEvent | null>(null);
  const [showErrorsDrawer, setShowErrorsDrawer] = useState(false);

  const [leftMode, setLeftMode] = useState<LeftMode>("files");
  const [fileFilter, setFileFilter] = useState("");
  const [symbolQuery, setSymbolQuery] = useState("");
  const [repoSymbols, setRepoSymbols] = useState<CodeSymbolItem[]>([]);
  const [loadingRepoSymbols, setLoadingRepoSymbols] = useState(false);

  const [selectedFile, setSelectedFile] = useState<RepositoryFileItem | null>(
    null
  );
  const [fileContent, setFileContent] = useState<FileContentResponse | null>(
    null
  );
  const [fileSymbols, setFileSymbols] = useState<CodeSymbolItem[]>([]);
  const [fileChunks, setFileChunks] = useState<CodeChunkItem[]>([]);
  const [fileImports, setFileImports] = useState<FileImportItem[]>([]);
  const [loadingFileData, setLoadingFileData] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("symbols");
  const [highlightRange, setHighlightRange] = useState<{
    startLine: number;
    endLine: number;
  } | null>(initialHighlightRange);
  const [selectedSymbolDetail, setSelectedSymbolDetail] =
    useState<CodeSymbolDetailResponse | null>(null);
  const [expandedChunkId, setExpandedChunkId] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const loadWorkspaceOverview = useCallback(async () => {
    setLoadingRepo(true);
    setErrorBanner(null);
    try {
      const [repoData, statusData, fileList] = await Promise.all([
        fetchRepositoryDetail(repoId),
        fetchParsingStatus(repoId),
        fetchRepositoryFiles(repoId),
      ]);
      setRepo(repoData);
      setParsingStatus(statusData);
      setFiles(fileList);

      setSelectedFile((current) => {
        if (current && fileList.some((f) => f.id === current.id)) {
          return fileList.find((f) => f.id === current.id) ?? current;
        }
        if (initialFileId) {
          const matched = fileList.find((f) => f.id === initialFileId);
          if (matched) return matched;
        }
        return fileList.find((f) => !f.is_excluded) ?? fileList[0] ?? null;
      });
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load repository explorer."
      );
    } finally {
      setLoadingRepo(false);
    }
  }, [repoId, initialFileId]);

  useEffect(() => {
    void loadWorkspaceOverview();
  }, [loadWorkspaceOverview]);

  const activeParseJobId =
    parsingStatus?.latest_parsing_job &&
    !TERMINAL_JOB_STATES.has(parsingStatus.latest_parsing_job.state)
      ? parsingStatus.latest_parsing_job.id
      : null;

  useEffect(() => {
    if (!activeParseJobId) {
      setLiveEvent(null);
      return;
    }
    return subscribeToJobEvents(activeParseJobId, {
      onEvent: (evt) => setLiveEvent(evt),
      onDone: () => void loadWorkspaceOverview(),
    });
  }, [activeParseJobId, loadWorkspaceOverview]);

  const loadSelectedFile = useCallback(
    async (file: RepositoryFileItem) => {
      setLoadingFileData(true);
      setFileError(null);
      setSelectedSymbolDetail(null);

      if (file.is_excluded) {
        setFileContent(null);
        setFileSymbols([]);
        setFileChunks([]);
        setFileImports([]);
        setFileError(
          `Excluded from viewing for security (${file.exclusion_reason || "sensitive file"}).`
        );
        setLoadingFileData(false);
        return;
      }

      try {
        const [contentData, symbolsData, chunksData, importsData] =
          await Promise.all([
            fetchFileContent(repoId, file.id),
            fetchFileSymbols(repoId, file.id),
            fetchFileChunks(repoId, file.id),
            fetchFileImports(repoId, file.id),
          ]);
        setFileContent(contentData);
        setFileSymbols(symbolsData);
        setFileChunks(chunksData);
        setFileImports(importsData);
      } catch (err) {
        setFileContent(null);
        setFileError(
          err instanceof ApiClientError
            ? err.message
            : "Unable to load file source content."
        );
      } finally {
        setLoadingFileData(false);
      }
    },
    [repoId]
  );

  useEffect(() => {
    if (selectedFile) {
      void loadSelectedFile(selectedFile);
    }
  }, [selectedFile, loadSelectedFile]);

  useEffect(() => {
    if (leftMode !== "repo-symbols") return;
    let active = true;
    const timer = setTimeout(async () => {
      setLoadingRepoSymbols(true);
      try {
        const items = await searchRepositorySymbols(repoId, {
          q: symbolQuery.trim() || undefined,
        });
        if (active) setRepoSymbols(items);
      } catch {
        if (active) setRepoSymbols([]);
      } finally {
        if (active) setLoadingRepoSymbols(false);
      }
    }, 180);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [leftMode, repoId, symbolQuery]);

  const workspaceRole = useMemo(() => {
    if (!repo) return "viewer";
    return workspaces.find((w) => w.id === repo.workspace_id)?.role ?? "viewer";
  }, [repo, workspaces]);

  const canParse = workspaceRole !== "viewer";

  const filteredFiles = useMemo(() => {
    const q = fileFilter.trim().toLowerCase();
    if (!q) return files;
    return files.filter((f) => f.file_path.toLowerCase().includes(q));
  }, [files, fileFilter]);

  const handleStartParsing = async () => {
    setErrorBanner(null);
    setStartingParse(true);
    try {
      await startRepositoryParsing(repoId);
      await loadWorkspaceOverview();
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Failed to start AST parsing job."
      );
    } finally {
      setStartingParse(false);
    }
  };

  const handleSelectSymbol = async (sym: CodeSymbolItem) => {
    if (selectedFile?.id !== sym.file_id) {
      const matchFile = files.find((f) => f.id === sym.file_id);
      if (matchFile) {
        setSelectedFile(matchFile);
      }
    }
    setHighlightRange({ startLine: sym.start_line, endLine: sym.end_line });
    setInspectorTab("symbols");
    try {
      const detail = await fetchSymbolDetail(repoId, sym.id);
      setSelectedSymbolDetail(detail);
    } catch {
      setSelectedSymbolDetail(null);
    }
  };

  const statusTone =
    parsingStatus?.repository_status === "ready" ||
    parsingStatus?.repository_status === "ready_for_embedding"
      ? "emerald"
      : parsingStatus?.repository_status === "parsing" ||
          parsingStatus?.repository_status === "indexing"
        ? "cyan"
        : parsingStatus?.repository_status === "failed"
          ? "rose"
          : "violet";

  return (
    <AppShell>
      <div className="space-y-4">
        {/* Top Breadcrumb & Parsing Status Bar */}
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
              File &amp; Symbol Explorer
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {parsingStatus ? (
              <Badge tone={statusTone}>
                {activeParseJobId ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : null}
                {(
                  liveEvent?.state ??
                  parsingStatus.repository_status
                ).replaceAll("_", " ")}
              </Badge>
            ) : null}

            {parsingStatus && parsingStatus.parsing_error_count > 0 ? (
              <Button
                type="button"
                variant="glass"
                size="sm"
                onClick={() => setShowErrorsDrawer((prev) => !prev)}
                className="h-8 border-amber-400/30 text-amber-200"
              >
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                {parsingStatus.parsing_error_count} Parse Warning
                {parsingStatus.parsing_error_count === 1 ? "" : "s"}
              </Button>
            ) : null}

            {canParse ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={startingParse || Boolean(activeParseJobId)}
                onClick={() => void handleStartParsing()}
                className="h-8"
              >
                {startingParse || activeParseJobId ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {parsingStatus?.current_index_version
                  ? "Re-parse AST"
                  : "Start AST Parsing"}
              </Button>
            ) : null}
          </div>
        </div>

        {/* Metrics Strip */}
        {parsingStatus ? (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                AST Files
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-cyan-200">
                {parsingStatus.metadata?.files_parsed_ast ?? 0}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Fallback Files
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-slate-200">
                {parsingStatus.metadata?.files_fallback_chunked ?? 0}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Symbols
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-violet-200">
                {parsingStatus.symbol_count}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Code Chunks
              </p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-emerald-200">
                {parsingStatus.chunk_count}
              </p>
            </GlassCard>
            <GlassCard className="px-3.5 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-slate-400">
                Index Version
              </p>
              <p className="mt-0.5 truncate font-mono text-xs text-slate-300">
                {parsingStatus.current_index_version ?? "Not parsed"}
              </p>
            </GlassCard>
          </div>
        ) : null}

        {/* Live Parsing Progress Bar */}
        {activeParseJobId ? (
          <GlassCard className="space-y-2 border-cyan-400/25 p-4">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-cyan-200">
                {liveEvent?.message || "Running Tree-sitter parsing & chunking..."}
              </span>
              <span className="font-mono text-cyan-300">
                {liveEvent?.progress_pct ??
                  parsingStatus?.latest_parsing_job?.progress_pct ??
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
                      parsingStatus?.latest_parsing_job?.progress_pct ??
                      0
                  )}%`,
                }}
              />
            </div>
          </GlassCard>
        ) : null}

        {/* Parsing Warnings Drawer */}
        {showErrorsDrawer && parsingStatus?.metadata?.parsing_errors?.length ? (
          <GlassCard className="space-y-2 border-amber-400/25 p-4">
            <h2 className="font-heading text-sm font-semibold text-amber-200">
              Malformed File Parsing Warnings (Non-Fatal)
            </h2>
            <div className="max-h-40 space-y-1.5 overflow-y-auto font-mono text-xs">
              {parsingStatus.metadata.parsing_errors.map((err, i) => (
                <div
                  key={`${err.file_path}:${err.line_number}:${i}`}
                  className="flex flex-wrap justify-between gap-2 rounded-lg bg-black/30 px-3 py-1.5 text-amber-100/90"
                >
                  <span>
                    {err.file_path}:{err.line_number}
                  </span>
                  <span className="text-slate-300">{err.message}</span>
                </div>
              ))}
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

        {/* Main 3-Pane IDE Explorer */}
        {loadingRepo ? (
          <GlassCard className="flex items-center gap-2 p-10 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
            Loading files and AST index...
          </GlassCard>
        ) : (
          <div className="grid gap-4 lg:grid-cols-12">
            {/* Left Pane: Folder Tree & Repo Symbol Search */}
            <GlassCard className="flex h-[680px] flex-col overflow-hidden p-3 lg:col-span-3">
              <div className="mb-2.5 grid grid-cols-2 gap-1 rounded-xl bg-white/[0.04] p-1">
                <button
                  type="button"
                  onClick={() => setLeftMode("files")}
                  className={`rounded-lg py-1.5 text-xs font-medium cursor-pointer ${
                    leftMode === "files"
                      ? "bg-violet-500/25 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Files ({files.length})
                </button>
                <button
                  type="button"
                  onClick={() => setLeftMode("repo-symbols")}
                  className={`rounded-lg py-1.5 text-xs font-medium cursor-pointer ${
                    leftMode === "repo-symbols"
                      ? "bg-violet-500/25 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  All Symbols
                </button>
              </div>

              {leftMode === "files" ? (
                <>
                  <div className="relative mb-2.5">
                    <Search
                      className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                      aria-hidden="true"
                    />
                    <Input
                      placeholder="Search files..."
                      value={fileFilter}
                      onChange={(e) => setFileFilter(e.target.value)}
                      className="h-8 pl-8 text-xs"
                    />
                  </div>
                  <div className="flex-1 overflow-y-auto">
                    <FolderTree
                      files={filteredFiles}
                      selectedFileId={selectedFile?.id ?? null}
                      onSelectFile={(file) => {
                        setSelectedFile(file);
                        setHighlightRange(null);
                      }}
                    />
                  </div>
                </>
              ) : (
                <>
                  <div className="relative mb-2.5">
                    <Search
                      className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                      aria-hidden="true"
                    />
                    <Input
                      placeholder="Search functions & classes..."
                      value={symbolQuery}
                      onChange={(e) => setSymbolQuery(e.target.value)}
                      className="h-8 pl-8 text-xs"
                    />
                  </div>
                  <div className="flex-1 space-y-1 overflow-y-auto">
                    {loadingRepoSymbols ? (
                      <p className="py-4 text-center text-xs text-slate-400">
                        Searching symbols...
                      </p>
                    ) : repoSymbols.length === 0 ? (
                      <p className="py-4 text-center text-xs text-slate-400">
                        {parsingStatus?.current_index_version
                          ? "No matching symbols found."
                          : "Run AST Parsing to extract symbols."}
                      </p>
                    ) : (
                      repoSymbols.map((sym) => (
                        <button
                          key={sym.id}
                          type="button"
                          onClick={() => void handleSelectSymbol(sym)}
                          className="w-full rounded-lg border border-transparent px-2.5 py-2 text-left hover:border-white/10 hover:bg-white/[0.05] cursor-pointer"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate font-mono text-xs font-medium text-cyan-200">
                              {sym.qualified_name}
                            </span>
                            <span className="rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-[10px] text-violet-200">
                              {sym.symbol_type}
                            </span>
                          </div>
                          <p className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                            {sym.file_path}:L{sym.start_line}
                          </p>
                        </button>
                      ))
                    )}
                  </div>
                </>
              )}
            </GlassCard>

            {/* Center Pane: Syntax-Highlighted Code Viewer */}
            <div className="h-[680px] lg:col-span-6">
              {loadingFileData ? (
                <GlassCard className="flex h-full items-center justify-center gap-2 text-sm text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
                  Loading source code...
                </GlassCard>
              ) : fileError ? (
                <GlassCard className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
                  <Lock className="h-8 w-8 text-amber-300" aria-hidden="true" />
                  <p className="font-heading text-base font-semibold text-white">
                    {selectedFile?.file_path}
                  </p>
                  <p className="max-w-md text-xs text-slate-400">{fileError}</p>
                </GlassCard>
              ) : fileContent ? (
                <CodeViewer
                  filePath={fileContent.file_path}
                  language={fileContent.language}
                  content={fileContent.content}
                  secretsRedactedCount={fileContent.secrets_redacted_count}
                  highlightRange={highlightRange}
                  onSelectLine={(line) =>
                    setHighlightRange({ startLine: line, endLine: line })
                  }
                />
              ) : (
                <GlassCard className="flex h-full items-center justify-center text-sm text-slate-400">
                  Select a file from the folder tree to inspect source code.
                </GlassCard>
              )}
            </div>

            {/* Right Pane: Symbols, Chunks & File Metadata/Imports */}
            <GlassCard className="flex h-[680px] flex-col overflow-hidden p-3 lg:col-span-3">
              <div className="mb-3 grid grid-cols-3 gap-1 rounded-xl bg-white/[0.04] p-1">
                {(
                  [
                    { id: "symbols", label: `Symbols (${fileSymbols.length})`, icon: Braces },
                    { id: "chunks", label: `Chunks (${fileChunks.length})`, icon: Blocks },
                    { id: "metadata", label: "Info", icon: Info },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setInspectorTab(item.id)}
                    className={`rounded-lg px-2 py-1.5 text-[11px] font-medium cursor-pointer ${
                      inspectorTab === item.id
                        ? "bg-violet-500/25 text-white"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              <div className="flex-1 space-y-2.5 overflow-y-auto pr-0.5">
                {/* Tab 1: Functions & Classes + Symbol Details */}
                {inspectorTab === "symbols" ? (
                  <>
                    {fileSymbols.length === 0 ? (
                      <p className="py-6 text-center text-xs text-slate-400">
                        {parsingStatus?.current_index_version
                          ? "No AST symbols in this file."
                          : "Click Start AST Parsing to extract functions & classes."}
                      </p>
                    ) : (
                      <div className="space-y-1.5">
                        {fileSymbols.map((sym) => {
                          const isSelected =
                            selectedSymbolDetail?.id === sym.id;
                          return (
                            <button
                              key={sym.id}
                              type="button"
                              onClick={() => void handleSelectSymbol(sym)}
                              className={`w-full rounded-xl border p-2.5 text-left transition-colors cursor-pointer ${
                                isSelected
                                  ? "border-cyan-400/40 bg-cyan-500/10"
                                  : "border-white/10 bg-white/[0.02] hover:border-white/20 hover:bg-white/[0.05]"
                              }`}
                            >
                              <div className="flex items-center justify-between gap-1.5">
                                <span className="truncate font-mono text-xs font-semibold text-white">
                                  {sym.qualified_name}
                                </span>
                                <span className="shrink-0 rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-[10px] text-violet-200">
                                  {sym.symbol_type}
                                </span>
                              </div>
                              <p className="mt-1 font-mono text-[10px] text-cyan-300/80">
                                L{sym.start_line}–L{sym.end_line}
                                {sym.is_exported ? " · exported" : ""}
                              </p>
                            </button>
                          );
                        })}
                      </div>
                    )}

                    {selectedSymbolDetail ? (
                      <div className="mt-3 space-y-2.5 rounded-xl border border-violet-400/30 bg-violet-500/[0.07] p-3 text-xs">
                        <div className="flex items-center gap-1.5 font-heading font-semibold text-white">
                          <Code2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                          Symbol Details
                        </div>
                        {selectedSymbolDetail.signature ? (
                          <p className="break-all font-mono text-[11px] text-cyan-200">
                            {selectedSymbolDetail.signature}
                          </p>
                        ) : null}
                        <p className="font-mono text-[10px] text-slate-400">
                          {selectedSymbolDetail.citation_location} · col{" "}
                          {selectedSymbolDetail.start_column}–
                          {selectedSymbolDetail.end_column}
                        </p>
                        {selectedSymbolDetail.parameters.length > 0 ? (
                          <div>
                            <p className="text-[10px] uppercase text-slate-400">
                              Parameters
                            </p>
                            <div className="mt-1 flex flex-wrap gap-1">
                              {selectedSymbolDetail.parameters.map((param) => (
                                <span
                                  key={param}
                                  className="rounded bg-black/40 px-1.5 py-0.5 font-mono text-[10px] text-slate-200"
                                >
                                  {param}
                                </span>
                              ))}
                            </div>
                          </div>
                        ) : null}
                        {selectedSymbolDetail.docstring ? (
                          <p className="rounded-lg bg-black/30 p-2 text-[11px] text-slate-300">
                            {selectedSymbolDetail.docstring}
                          </p>
                        ) : null}
                        {selectedSymbolDetail.relationships.length > 0 ? (
                          <div>
                            <p className="flex items-center gap-1 text-[10px] uppercase text-slate-400">
                              <GitFork className="h-3 w-3" aria-hidden="true" />
                              Relationships
                            </p>
                            <ul className="mt-1 space-y-1">
                              {selectedSymbolDetail.relationships.map((rel) => (
                                <li
                                  key={rel.id}
                                  className="font-mono text-[10px] text-slate-300"
                                >
                                  <span className="text-violet-300">
                                    {rel.relationship_type}
                                  </span>{" "}
                                  → {rel.target_name} (L{rel.line_number})
                                </li>
                              ))}
                            </ul>
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </>
                ) : null}

                {/* Tab 2: Generated Code Chunks */}
                {inspectorTab === "chunks" ? (
                  fileChunks.length === 0 ? (
                    <p className="py-6 text-center text-xs text-slate-400">
                      No chunks generated yet for this file.
                    </p>
                  ) : (
                    fileChunks.map((chunk) => {
                      const expanded = expandedChunkId === chunk.id;
                      return (
                        <div
                          key={chunk.id}
                          className="rounded-xl border border-white/10 bg-white/[0.02] p-3 text-xs"
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setHighlightRange({
                                startLine: chunk.start_line,
                                endLine: chunk.end_line,
                              });
                              setExpandedChunkId(expanded ? null : chunk.id);
                            }}
                            className="w-full text-left cursor-pointer"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="flex items-center gap-1.5 font-mono text-[11px] font-semibold text-cyan-200">
                                <Layers className="h-3 w-3" aria-hidden="true" />
                                #{chunk.chunk_index + 1} · {chunk.chunk_type}
                              </span>
                              <span className="font-mono text-[10px] text-slate-400">
                                ~{chunk.token_count} tok
                              </span>
                            </div>
                            {chunk.symbol_name ? (
                              <p className="mt-1 truncate font-mono text-[11px] text-white">
                                {chunk.parent_symbol
                                  ? `${chunk.parent_symbol}.${chunk.symbol_name}`
                                  : chunk.symbol_name}
                              </p>
                            ) : null}
                            <p className="mt-0.5 font-mono text-[10px] text-slate-400">
                              L{chunk.start_line}–L{chunk.end_line}
                              {chunk.symbol_ids.length > 0
                                ? ` · ${chunk.symbol_ids.length} sym`
                                : ""}
                              {chunk.contains_redacted_secrets
                                ? " · redacted"
                                : ""}
                            </p>
                          </button>

                          {expanded ? (
                            <pre className="mt-2 max-h-48 overflow-auto rounded-lg border border-white/10 bg-[#060A13] p-2 font-mono text-[10px] leading-relaxed text-slate-300">
                              {chunk.embedding_text}
                            </pre>
                          ) : null}
                        </div>
                      );
                    })
                  )
                ) : null}

                {/* Tab 3: File Metadata & Extracted Imports */}
                {inspectorTab === "metadata" ? (
                  <div className="space-y-4 text-xs">
                    {fileContent ? (
                      <div className="space-y-2 rounded-xl border border-white/10 bg-white/[0.02] p-3">
                        <p className="flex items-center gap-1.5 font-heading font-semibold text-white">
                          <FileCode2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                          File Metadata
                        </p>
                        <dl className="space-y-1.5 font-mono text-[11px]">
                          <div className="flex justify-between gap-2">
                            <dt className="text-slate-400">Parser</dt>
                            <dd className="text-slate-200">
                              {fileContent.parser_type}
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-slate-400">Status</dt>
                            <dd className="text-cyan-200">
                              {fileContent.parse_status}
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-slate-400">Lines</dt>
                            <dd className="text-slate-200">
                              {fileContent.line_count}
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-slate-400">Size</dt>
                            <dd className="text-slate-200">
                              {fileContent.byte_size} B
                            </dd>
                          </div>
                          <div className="flex justify-between gap-2">
                            <dt className="text-slate-400">SHA-256</dt>
                            <dd className="text-slate-300">
                              {fileContent.content_hash.slice(0, 12)}
                            </dd>
                          </div>
                        </dl>
                        {fileContent.parse_error ? (
                          <p className="rounded-lg border border-amber-400/25 bg-amber-500/10 p-2 text-[11px] text-amber-200">
                            {fileContent.parse_error}
                          </p>
                        ) : null}
                      </div>
                    ) : null}

                    <div className="space-y-2">
                      <p className="font-heading font-semibold text-white">
                        Imports ({fileImports.length})
                      </p>
                      {fileImports.length === 0 ? (
                        <p className="text-slate-400">
                          No static imports extracted from this file.
                        </p>
                      ) : (
                        fileImports.map((imp) => (
                          <button
                            key={imp.id}
                            type="button"
                            onClick={() =>
                              setHighlightRange({
                                startLine: imp.line_number,
                                endLine: imp.line_number,
                              })
                            }
                            className="w-full rounded-xl border border-white/10 bg-white/[0.02] p-2.5 text-left hover:border-white/20 cursor-pointer"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-mono text-[11px] font-semibold text-cyan-200">
                                {imp.source_module}
                              </span>
                              <span className="font-mono text-[10px] text-slate-400">
                                L{imp.line_number}
                              </span>
                            </div>
                            {imp.imported_names.length > 0 ? (
                              <p className="mt-1 truncate font-mono text-[10px] text-slate-300">
                                {imp.imported_names.join(", ")}
                              </p>
                            ) : null}
                          </button>
                        ))
                      )}
                    </div>
                  </div>
                ) : null}
              </div>
            </GlassCard>
          </div>
        )}
      </div>
    </AppShell>
  );
}

export default function RepositoryExplorerPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
          Loading File &amp; Symbol Explorer...
        </div>
      }
    >
      <ExplorerContent />
    </Suspense>
  );
}
