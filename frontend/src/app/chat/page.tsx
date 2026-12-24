"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  AlertCircle,
  Ban,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  Cpu,
  FileCode2,
  GitBranch,
  Loader2,
  MessageSquare,
  MessageSquarePlus,
  Network,
  Pencil,
  RotateCcw,
  Search,
  Send,
  Settings2,
  SlidersHorizontal,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  User as UserIcon,
  X,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { CitationViewerPanel } from "@/components/chat/citation-viewer-panel";
import { MarkdownAnswer } from "@/components/chat/markdown-answer";
import { AppShell } from "@/components/layout/app-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  cancelChatRun,
  createChatRun,
  deleteConversation,
  fetchChatConfiguration,
  fetchConversationDetail,
  listConversations,
  listRepositories,
  renameConversation,
  retryChatRun,
  submitMessageFeedback,
  subscribeToChatRunEvents,
} from "@/lib/api";
import type {
  ChatCitation,
  ChatConfiguration,
  ChatMessage,
  ChatRunMetrics,
  ChatRunResponse,
  ConversationDetail,
  ConversationSummary,
  FeedbackRating,
  LLMProviderName,
  ResponseStyle,
} from "@/types/chat";
import { TERMINAL_CHAT_RUN_STATES } from "@/types/chat";
import type { RepositorySummary } from "@/types/repository";
import type { RetrievalMode } from "@/types/search";

const SAMPLE_PROMPTS = [
  "Explain the complete authentication flow in this repository.",
  "Where is JWT token validation implemented?",
  "How does the frontend communicate with the backend?",
  "Which functions handle database connections?",
];

function ChatWorkspaceContent() {
  const searchParams = useSearchParams();
  const { activeWorkspace } = useAuth();
  const initialRepoId = searchParams.get("repoId");
  const initialConvId = searchParams.get("conversationId");

  const [repositories, setRepositories] = useState<RepositorySummary[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>(initialRepoId ?? "");
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [convSearch, setConvSearch] = useState("");
  const [activeConv, setActiveConv] = useState<ConversationDetail | null>(null);
  const [chatConfig, setChatConfig] = useState<ChatConfiguration | null>(null);

  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingConv, setLoadingConv] = useState(false);

  // Rename conversation inline state
  const [renamingConvId, setRenamingConvId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");

  // Retrieval & provider settings
  const [showConfigPanel, setShowConfigPanel] = useState(false);
  const [provider, setProvider] = useState<LLMProviderName>("gemini");
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>("hybrid_reranked");
  const [topK, setTopK] = useState(6);
  const [candidateLimit, setCandidateLimit] = useState(30);
  const [contextBudget, setContextBudget] = useState(4500);
  const [responseStyle, setResponseStyle] = useState<ResponseStyle>("concise");
  const [enableGraphExpansion, setEnableGraphExpansion] = useState(false);
  const [pathPrefix, setPathPrefix] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");

  // Prompt & active run streaming state
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [activeRun, setActiveRun] = useState<ChatRunResponse | null>(null);
  const [streamStageMessage, setStreamStageMessage] = useState<string>("");
  const [streamedText, setStreamedText] = useState<string>("");
  const [streamCitations, setStreamCitations] = useState<ChatCitation[]>([]);
  const [streamMetrics, setStreamMetrics] = useState<ChatRunMetrics | null>(null);
  const [cancelling, setCancelling] = useState(false);

  // Citation viewer & message metrics drawers
  const [selectedCitation, setSelectedCitation] = useState<ChatCitation | null>(null);
  const [expandedMetricsMsgId, setExpandedMetricsMsgId] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const unsubscribeRef = useRef<(() => void) | null>(null);

  const selectedRepo = useMemo(
    () => repositories.find((r) => r.id === selectedRepoId) ?? null,
    [repositories, selectedRepoId]
  );

  const repoLanguages = useMemo(
    () => Object.keys(selectedRepo?.language_stats || {}).sort(),
    [selectedRepo?.language_stats]
  );

  const refreshConversations = useCallback(async () => {
    if (!activeWorkspace) return;
    try {
      const items = await listConversations(activeWorkspace.id, {
        q: convSearch.trim() || undefined,
      });
      setConversations(items);
    } catch {
      // Keep existing list on transient filter error
    }
  }, [activeWorkspace, convSearch]);

  const loadConversation = useCallback(async (conversationId: string) => {
    setLoadingConv(true);
    setErrorBanner(null);
    try {
      const detail = await fetchConversationDetail(conversationId);
      setActiveConv(detail);
      setSelectedRepoId(detail.repository_id);
      if (
        detail.latest_run &&
        !TERMINAL_CHAT_RUN_STATES.has(detail.latest_run.status)
      ) {
        setActiveRun(detail.latest_run);
      }
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load conversation."
      );
    } finally {
      setLoadingConv(false);
    }
  }, []);

  // Load workspace repositories, chat configuration, and conversations
  useEffect(() => {
    if (!activeWorkspace) return;
    let mounted = true;
    const init = async () => {
      setLoadingInit(true);
      setErrorBanner(null);
      try {
        const [repos, cfg, convs] = await Promise.all([
          listRepositories(activeWorkspace.id),
          fetchChatConfiguration(activeWorkspace.id),
          listConversations(activeWorkspace.id),
        ]);
        if (!mounted) return;
        setRepositories(repos);
        setChatConfig(cfg);
        setConversations(convs);

        setProvider(cfg.default_provider);
        setRetrievalMode(cfg.default_retrieval_mode);
        setTopK(cfg.default_top_k);
        setCandidateLimit(cfg.default_candidate_limit);
        setContextBudget(cfg.default_context_token_budget);

        if (initialConvId && convs.some((c) => c.id === initialConvId)) {
          await loadConversation(initialConvId);
        } else {
          const targetRepo =
            (initialRepoId && repos.find((r) => r.id === initialRepoId)) ||
            repos.find((r) => r.status === "ready") ||
            repos[0];
          if (targetRepo) {
            setSelectedRepoId(targetRepo.id);
          }
        }
      } catch (err) {
        if (mounted) {
          setErrorBanner(
            err instanceof ApiClientError
              ? err.message
              : "Unable to initialize AI Chat workspace."
          );
        }
      } finally {
        if (mounted) setLoadingInit(false);
      }
    };
    void init();
    return () => {
      mounted = false;
    };
  }, [activeWorkspace, initialConvId, initialRepoId, loadConversation]);

  // Search conversations debounce
  useEffect(() => {
    if (!activeWorkspace) return;
    const timer = setTimeout(() => {
      void refreshConversations();
    }, 200);
    return () => clearTimeout(timer);
  }, [activeWorkspace, convSearch, refreshConversations]);

  // Subscribe to active chat run SSE stream (reconnectable, deduplicated)
  useEffect(() => {
    if (!activeRun || TERMINAL_CHAT_RUN_STATES.has(activeRun.status)) {
      return;
    }

    unsubscribeRef.current?.();
    const unsub = subscribeToChatRunEvents(activeRun.id, {
      onEvent: (event) => {
        if (event.type === "status") {
          setStreamStageMessage(event.message);
        } else if (event.type === "citations") {
          setStreamCitations(event.citations);
        } else if (event.type === "token") {
          setStreamedText((prev) => prev + event.delta);
        } else if (event.type === "metrics") {
          setStreamMetrics(event.metrics);
        } else if (event.type === "error") {
          setErrorBanner(
            event.first_token_emitted
              ? `Stream interrupted (${event.code}): ${event.message}`
              : `${event.code}: ${event.message}`
          );
        }
      },
      onTerminal: async () => {
        const convId = activeRun.conversation_id;
        setActiveRun(null);
        setStreamStageMessage("");
        setStreamedText("");
        setStreamCitations([]);
        setStreamMetrics(null);
        setCancelling(false);
        await Promise.all([loadConversation(convId), refreshConversations()]);
      },
    });
    unsubscribeRef.current = unsub;

    return () => {
      unsub();
    };
  }, [activeRun, loadConversation, refreshConversations]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeConv?.messages.length, streamedText]);

  // Group sidebar conversations by repository name
  const groupedConversations = useMemo(() => {
    const groups = new Map<string, ConversationSummary[]>();
    for (const c of conversations) {
      const list = groups.get(c.repository_name) ?? [];
      list.push(c);
      groups.set(c.repository_name, list);
    }
    return Array.from(groups.entries());
  }, [conversations]);

  const isStreaming = Boolean(
    activeRun && !TERMINAL_CHAT_RUN_STATES.has(activeRun.status)
  );

  const handleNewConversation = () => {
    unsubscribeRef.current?.();
    setActiveRun(null);
    setActiveConv(null);
    setStreamedText("");
    setStreamCitations([]);
    setStreamMetrics(null);
    setStreamStageMessage("");
    setSelectedCitation(null);
    setErrorBanner(null);
  };

  const handleSend = async (overrideQuestion?: string) => {
    const prompt = (overrideQuestion ?? question).trim();
    if (!prompt || !selectedRepoId || sending || isStreaming) return;

    setErrorBanner(null);
    setSending(true);
    setStreamedText("");
    setStreamCitations([]);
    setStreamMetrics(null);
    setStreamStageMessage("Queueing grounded RAG execution...");

    try {
      const run = await createChatRun({
        repository_id: selectedRepoId,
        conversation_id: activeConv?.id ?? null,
        question: prompt,
        provider,
        retrieval_settings: {
          mode: retrievalMode,
          top_k: topK,
          candidate_limit: candidateLimit,
          context_token_budget: contextBudget,
          enable_graph_expansion:
            Boolean(chatConfig?.graph_expansion_available) &&
            enableGraphExpansion,
          response_style: responseStyle,
          languages: languageFilter ? [languageFilter] : [],
          path_prefix: pathPrefix.trim() || null,
        },
      });
      setQuestion("");
      setActiveRun(run);
      await Promise.all([
        loadConversation(run.conversation_id),
        refreshConversations(),
      ]);
    } catch (err) {
      setStreamStageMessage("");
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Failed to start chat execution."
      );
    } finally {
      setSending(false);
    }
  };

  const handleCancel = async () => {
    if (!activeRun || cancelling) return;
    setCancelling(true);
    try {
      await cancelChatRun(activeRun.id);
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to cancel active generation."
      );
      setCancelling(false);
    }
  };

  const handleRetryRun = async (runId: string) => {
    if (isStreaming) return;
    setErrorBanner(null);
    setStreamedText("");
    setStreamCitations([]);
    setStreamMetrics(null);
    setStreamStageMessage("Regenerating grounded response...");
    try {
      const newRun = await retryChatRun(runId);
      setActiveRun(newRun);
    } catch (err) {
      setStreamStageMessage("");
      setErrorBanner(
        err instanceof ApiClientError ? err.message : "Failed to retry run."
      );
    }
  };

  const handleFeedback = async (msg: ChatMessage, rating: FeedbackRating) => {
    try {
      const fb = await submitMessageFeedback(msg.id, { rating });
      setActiveConv((prev) =>
        prev
          ? {
              ...prev,
              messages: prev.messages.map((m) =>
                m.id === msg.id ? { ...m, feedback: fb } : m
              ),
            }
          : prev
      );
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Failed to submit feedback."
      );
    }
  };

  const handleCopyMessage = async (msg: ChatMessage) => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopiedMsgId(msg.id);
      setTimeout(() => setCopiedMsgId(null), 1500);
    } catch {
      // Clipboard unavailable
    }
  };

  const handleRenameSubmit = async (convId: string) => {
    const cleaned = renameDraft.trim();
    if (!cleaned) {
      setRenamingConvId(null);
      return;
    }
    try {
      const updated = await renameConversation(convId, cleaned);
      setConversations((prev) =>
        prev.map((c) => (c.id === convId ? updated : c))
      );
      if (activeConv?.id === convId) {
        setActiveConv((prev) => (prev ? { ...prev, title: updated.title } : prev));
      }
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to rename conversation."
      );
    } finally {
      setRenamingConvId(null);
    }
  };

  const handleDeleteConversation = async (convId: string) => {
    try {
      await deleteConversation(convId);
      setConversations((prev) => prev.filter((c) => c.id !== convId));
      if (activeConv?.id === convId) {
        handleNewConversation();
      }
    } catch (err) {
      setErrorBanner(
        err instanceof ApiClientError
          ? err.message
          : "Unable to delete conversation."
      );
    }
  };

  const activeProviderInfo = chatConfig?.providers.find(
    (p) => p.provider === provider
  );

  return (
    <AppShell>
      <div className="space-y-4">
        {errorBanner ? (
          <div
            role="alert"
            className="flex items-start justify-between gap-3 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3 text-xs text-rose-200"
          >
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{errorBanner}</span>
            </div>
            <button
              type="button"
              onClick={() => setErrorBanner(null)}
              aria-label="Dismiss error"
              className="text-rose-200/70 hover:text-white cursor-pointer"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        ) : null}

        {loadingInit ? (
          <GlassCard className="flex items-center gap-2 p-10 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
            Loading AI Chat workspace...
          </GlassCard>
        ) : (
          <div className="grid gap-4 lg:grid-cols-12">
            {/* A. Left Sidebar: Conversations grouped by repository */}
            <GlassCard className="flex h-[740px] flex-col overflow-hidden p-3 lg:col-span-3">
              <div className="mb-3 flex items-center justify-between gap-2">
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  onClick={handleNewConversation}
                  className="h-9 flex-1 justify-center"
                >
                  <MessageSquarePlus className="h-4 w-4" aria-hidden="true" />
                  New Chat
                </Button>
                <Link
                  href="/settings/ai"
                  title="LLM Provider Settings"
                  className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.04] text-slate-300 hover:bg-white/[0.08] hover:text-white"
                >
                  <Settings2 className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>

              {/* Repository Selector */}
              <div className="mb-2.5 space-y-1">
                <label
                  htmlFor="chat-repo-select"
                  className="block font-mono text-[10px] uppercase tracking-wider text-slate-400"
                >
                  Repository Context
                </label>
                <select
                  id="chat-repo-select"
                  value={selectedRepoId}
                  onChange={(e) => {
                    setSelectedRepoId(e.target.value);
                    if (activeConv && activeConv.repository_id !== e.target.value) {
                      handleNewConversation();
                    }
                  }}
                  className="h-9 w-full rounded-xl border border-white/15 bg-[#0A1020] px-2.5 text-xs text-slate-100 focus:border-cyan-400/50 focus:outline-none"
                >
                  {repositories.length === 0 ? (
                    <option value="">No repositories connected</option>
                  ) : (
                    repositories.map((repo) => (
                      <option key={repo.id} value={repo.id}>
                        {repo.name} ({repo.status.replaceAll("_", " ")})
                      </option>
                    ))
                  )}
                </select>
              </div>

              {/* Search conversations */}
              <div className="relative mb-3">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                  aria-hidden="true"
                />
                <Input
                  value={convSearch}
                  onChange={(e) => setConvSearch(e.target.value)}
                  placeholder="Search conversations..."
                  className="h-8 pl-8 text-xs"
                />
              </div>

              {/* Grouped conversation list */}
              <div className="flex-1 space-y-3 overflow-y-auto pr-0.5">
                {groupedConversations.length === 0 ? (
                  <p className="py-8 text-center text-xs text-slate-500">
                    No conversations yet. Ask a question to begin.
                  </p>
                ) : (
                  groupedConversations.map(([repoName, items]) => (
                    <div key={repoName} className="space-y-1">
                      <p className="truncate px-1.5 font-mono text-[10px] uppercase tracking-wider text-slate-500">
                        {repoName}
                      </p>
                      {items.map((conv) => {
                        const isSelected = activeConv?.id === conv.id;
                        const isRenaming = renamingConvId === conv.id;
                        return (
                          <div
                            key={conv.id}
                            className={`group flex items-center justify-between gap-1 rounded-xl border px-2.5 py-2 transition-colors ${
                              isSelected
                                ? "border-cyan-400/35 bg-cyan-500/10 text-white"
                                : "border-transparent bg-white/[0.02] text-slate-300 hover:border-white/10 hover:bg-white/[0.05]"
                            }`}
                          >
                            {isRenaming ? (
                              <form
                                onSubmit={(e) => {
                                  e.preventDefault();
                                  void handleRenameSubmit(conv.id);
                                }}
                                className="flex flex-1 items-center gap-1"
                              >
                                <Input
                                  value={renameDraft}
                                  onChange={(e) => setRenameDraft(e.target.value)}
                                  className="h-7 text-xs"
                                  autoFocus
                                />
                                <Button
                                  type="submit"
                                  size="sm"
                                  variant="ghost"
                                  className="h-7 px-1.5 text-emerald-300"
                                >
                                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                                </Button>
                              </form>
                            ) : (
                              <>
                                <button
                                  type="button"
                                  onClick={() => void loadConversation(conv.id)}
                                  className="min-w-0 flex-1 text-left cursor-pointer"
                                >
                                  <p className="truncate text-xs font-medium">
                                    {conv.title}
                                  </p>
                                  <p className="font-mono text-[10px] text-slate-500">
                                    {conv.message_count} msg
                                    {conv.message_count === 1 ? "" : "s"}
                                  </p>
                                </button>
                                <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover:opacity-100">
                                  <button
                                    type="button"
                                    aria-label={`Rename ${conv.title}`}
                                    onClick={() => {
                                      setRenamingConvId(conv.id);
                                      setRenameDraft(conv.title);
                                    }}
                                    className="rounded p-1 text-slate-400 hover:bg-white/10 hover:text-white cursor-pointer"
                                  >
                                    <Pencil className="h-3 w-3" aria-hidden="true" />
                                  </button>
                                  <button
                                    type="button"
                                    aria-label={`Delete ${conv.title}`}
                                    onClick={() =>
                                      void handleDeleteConversation(conv.id)
                                    }
                                    className="rounded p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-200 cursor-pointer"
                                  >
                                    <Trash2 className="h-3 w-3" aria-hidden="true" />
                                  </button>
                                </div>
                              </>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  ))
                )}
              </div>
            </GlassCard>

            {/* B. Main Chat Area */}
            <GlassCard
              className={`flex h-[740px] flex-col overflow-hidden p-0 ${
                selectedCitation ? "lg:col-span-5" : "lg:col-span-9"
              }`}
            >
              {/* Chat Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-white/[0.02] px-4 py-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <MessageSquare
                      className="h-4 w-4 shrink-0 text-cyan-300"
                      aria-hidden="true"
                    />
                    <h1 className="truncate font-heading text-sm font-semibold text-white">
                      {activeConv?.title ?? "New Codebase Conversation"}
                    </h1>
                  </div>
                  {selectedRepo ? (
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-400">
                      <span className="inline-flex items-center gap-1 text-cyan-200">
                        <GitBranch className="h-3 w-3" aria-hidden="true" />
                        {selectedRepo.name} · {selectedRepo.branch}
                      </span>
                      <span>
                        {selectedRepo.embedded_chunk_count}/{selectedRepo.chunk_count}{" "}
                        chunks indexed
                      </span>
                      <span>· {retrievalMode.replaceAll("_", " ")}</span>
                    </div>
                  ) : null}
                </div>

                <div className="flex items-center gap-2">
                  <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.03] px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-cyan-400/35">
                    <input
                      type="checkbox"
                      checked={enableGraphExpansion}
                      onChange={(e) => setEnableGraphExpansion(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-white/20 bg-[#070B14] accent-cyan-400"
                    />
                    <Network className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                    <span>Use Architecture Graph</span>
                  </label>
                  <Badge
                    tone={activeProviderInfo?.configured ? "emerald" : "amber"}
                  >
                    <Cpu className="h-3 w-3" aria-hidden="true" />
                    {provider}
                  </Badge>
                  <Button
                    type="button"
                    variant="glass"
                    size="sm"
                    onClick={() => setShowConfigPanel((prev) => !prev)}
                    className="h-8 text-xs"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                    Retrieval
                  </Button>
                </div>
              </div>

              {/* E. Collapsible Retrieval & Provider Configuration Panel */}
              {showConfigPanel ? (
                <div className="border-b border-white/10 bg-[#0A1020]/90 px-4 py-3 text-xs">
                  <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-4">
                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        LLM Provider
                      </label>
                      <select
                        value={provider}
                        onChange={(e) =>
                          setProvider(e.target.value as LLMProviderName)
                        }
                        className="h-8 w-full rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                      >
                        {(chatConfig?.providers ?? []).map((p) => (
                          <option key={p.provider} value={p.provider}>
                            {p.display_name} ({p.configured ? "Ready" : "Not set"})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Retrieval Mode
                      </label>
                      <select
                        value={retrievalMode}
                        onChange={(e) =>
                          setRetrievalMode(e.target.value as RetrievalMode)
                        }
                        className="h-8 w-full rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                      >
                        <option value="hybrid_reranked">Hybrid + Rerank</option>
                        <option value="hybrid">Hybrid (RRF)</option>
                        <option value="vector">Vector Only</option>
                        <option value="bm25">BM25S Only</option>
                      </select>
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Top-K / Candidates
                      </label>
                      <div className="flex gap-1.5">
                        <Input
                          type="number"
                          min={1}
                          max={20}
                          value={topK}
                          onChange={(e) => setTopK(Number(e.target.value) || 6)}
                          className="h-8 w-16 text-xs"
                          aria-label="Top K chunks"
                        />
                        <Input
                          type="number"
                          min={5}
                          max={100}
                          value={candidateLimit}
                          onChange={(e) =>
                            setCandidateLimit(Number(e.target.value) || 30)
                          }
                          className="h-8 w-20 text-xs"
                          aria-label="Candidate limit"
                        />
                      </div>
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Context Budget (tok)
                      </label>
                      <Input
                        type="number"
                        min={500}
                        max={32000}
                        step={500}
                        value={contextBudget}
                        onChange={(e) =>
                          setContextBudget(Number(e.target.value) || 4500)
                        }
                        className="h-8 text-xs"
                      />
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Language Filter
                      </label>
                      <select
                        value={languageFilter}
                        onChange={(e) => setLanguageFilter(e.target.value)}
                        className="h-8 w-full rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                      >
                        <option value="">All languages</option>
                        {repoLanguages.map((l) => (
                          <option key={l} value={l}>
                            {l}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Path Prefix
                      </label>
                      <Input
                        value={pathPrefix}
                        onChange={(e) => setPathPrefix(e.target.value)}
                        placeholder="e.g., backend/app/"
                        className="h-8 text-xs"
                      />
                    </div>

                    <div className="space-y-1">
                      <label className="block font-mono text-[10px] uppercase text-slate-400">
                        Answer Detail
                      </label>
                      <select
                        value={responseStyle}
                        onChange={(e) =>
                          setResponseStyle(e.target.value as ResponseStyle)
                        }
                        className="h-8 w-full rounded-lg border border-white/15 bg-[#070B14] px-2 text-xs text-slate-200"
                      >
                        <option value="concise">Concise (Default)</option>
                        <option value="detailed">Detailed Technical</option>
                      </select>
                    </div>

                    <div className="flex flex-col justify-end gap-1.5">
                      <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-slate-200">
                        <input
                          type="checkbox"
                          checked={enableGraphExpansion}
                          onChange={(e) =>
                            setEnableGraphExpansion(e.target.checked)
                          }
                          className="h-3.5 w-3.5 rounded border-white/20 bg-[#070B14] accent-cyan-400"
                        />
                        <span>Use Architecture Graph</span>
                      </label>
                      <Link
                        href={
                          selectedRepo
                            ? `/repos/${selectedRepo.id}/architecture`
                            : "/settings/ai"
                        }
                        className="inline-flex items-center gap-1 text-[11px] text-cyan-300 hover:underline"
                      >
                        {selectedRepo
                          ? "Open Architecture Graph →"
                          : "Provider Settings →"}
                      </Link>
                    </div>
                  </div>
                </div>
              ) : null}

              {/* Provider warning banner if chosen provider is unconfigured */}
              {activeProviderInfo && !activeProviderInfo.configured ? (
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-400/20 bg-amber-500/10 px-4 py-2 text-[11px] text-amber-200">
                  <span>{activeProviderInfo.status_message}</span>
                  <Link
                    href="/settings/ai"
                    className="font-medium text-amber-100 underline"
                  >
                    Inspect Providers
                  </Link>
                </div>
              ) : null}

              {/* Messages Feed */}
              <div className="flex-1 space-y-4 overflow-y-auto p-4">
                {loadingConv ? (
                  <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-400">
                    <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
                    Loading conversation history...
                  </div>
                ) : !activeConv && !isStreaming ? (
                  <div className="flex h-full flex-col items-center justify-center space-y-5 text-center">
                    <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-violet-500/25 to-cyan-500/25 text-cyan-300">
                      <Sparkles className="h-6 w-6" aria-hidden="true" />
                    </div>
                    <div className="max-w-md space-y-1.5">
                      <h2 className="font-heading text-lg font-semibold text-white">
                        Ask RepoMind about your codebase
                      </h2>
                      <p className="text-xs text-slate-400">
                        Answers are grounded strictly in retrieved source chunks
                        with clickable [E1] citations linking to exact lines.
                      </p>
                    </div>
                    {selectedRepo && selectedRepo.chunk_count > 0 ? (
                      <div className="grid max-w-xl gap-2 sm:grid-cols-2">
                        {SAMPLE_PROMPTS.map((sample) => (
                          <button
                            key={sample}
                            type="button"
                            onClick={() => void handleSend(sample)}
                            className="rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5 text-left text-xs text-slate-300 transition-colors hover:border-cyan-400/35 hover:bg-cyan-500/10 hover:text-white cursor-pointer"
                          >
                            {sample}
                          </button>
                        ))}
                      </div>
                    ) : (
                      <p className="rounded-xl border border-amber-400/25 bg-amber-500/10 px-4 py-2 text-xs text-amber-200">
                        Select an indexed repository (Stage 3 parsed &amp; Stage 4
                        indexed) before starting a chat.
                      </p>
                    )}
                  </div>
                ) : (
                  <>
                    {(activeConv?.messages ?? []).map((msg) => {
                      const isUser = msg.role === "user";
                      const metricsOpen = expandedMetricsMsgId === msg.id;
                      return (
                        <motion.div
                          key={msg.id}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          className={`flex gap-3 ${
                            isUser ? "justify-end" : "justify-start"
                          }`}
                        >
                          {!isUser ? (
                            <span className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-violet-500/30 to-cyan-500/30 text-cyan-200">
                              <Bot className="h-4 w-4" aria-hidden="true" />
                            </span>
                          ) : null}

                          <div
                            className={`max-w-[88%] space-y-2.5 rounded-2xl border px-4 py-3 ${
                              isUser
                                ? "border-violet-400/30 bg-violet-500/15 text-white"
                                : "border-white/10 bg-white/[0.03] text-slate-200"
                            }`}
                          >
                            {isUser ? (
                              <p className="whitespace-pre-wrap text-sm">
                                {msg.content}
                              </p>
                            ) : (
                              <>
                                <MarkdownAnswer
                                  content={msg.content}
                                  citations={msg.citations}
                                  onSelectCitation={(c) => setSelectedCitation(c)}
                                />

                                {msg.is_partial ? (
                                  <Badge tone="amber" className="text-[10px]">
                                    Partial response (stopped early)
                                  </Badge>
                                ) : null}

                                {/* C. Clickable Source Citations */}
                                {msg.citations.length > 0 ? (
                                  <div className="space-y-1.5 border-t border-white/10 pt-2.5">
                                    <p className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                                      Verified Source Citations ({msg.citations.length})
                                    </p>
                                    <div className="flex flex-wrap gap-1.5">
                                      {msg.citations.map((cite) => (
                                        <button
                                          key={`${msg.id}-${cite.citation_id}`}
                                          type="button"
                                          onClick={() => setSelectedCitation(cite)}
                                          className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-400/30 bg-cyan-500/10 px-2.5 py-1 font-mono text-[10px] text-cyan-100 transition-colors hover:bg-cyan-500/25 cursor-pointer"
                                        >
                                          <FileCode2
                                            className="h-3 w-3 text-cyan-300"
                                            aria-hidden="true"
                                          />
                                          <span className="font-bold">
                                            [{cite.citation_id}]
                                          </span>
                                          <span className="max-w-[180px] truncate">
                                            {cite.file_path}
                                          </span>
                                          <span className="text-cyan-300/80">
                                            L{cite.start_line}–{cite.end_line}
                                          </span>
                                        </button>
                                      ))}
                                    </div>
                                  </div>
                                ) : null}

                                {/* Action Bar: Copy, Regenerate, Feedback, Response Info */}
                                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/5 pt-2 text-[11px] text-slate-400">
                                  <div className="flex items-center gap-1">
                                    <button
                                      type="button"
                                      onClick={() => void handleCopyMessage(msg)}
                                      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 hover:bg-white/[0.06] hover:text-white cursor-pointer"
                                    >
                                      {copiedMsgId === msg.id ? (
                                        <Check className="h-3 w-3 text-emerald-300" aria-hidden="true" />
                                      ) : (
                                        <Copy className="h-3 w-3" aria-hidden="true" />
                                      )}
                                      {copiedMsgId === msg.id ? "Copied" : "Copy"}
                                    </button>

                                    {msg.run_id ? (
                                      <button
                                        type="button"
                                        disabled={isStreaming}
                                        onClick={() =>
                                          msg.run_id && void handleRetryRun(msg.run_id)
                                        }
                                        className="inline-flex items-center gap-1 rounded-lg px-2 py-1 hover:bg-white/[0.06] hover:text-white disabled:opacity-40 cursor-pointer"
                                      >
                                        <RotateCcw className="h-3 w-3" aria-hidden="true" />
                                        Regenerate
                                      </button>
                                    ) : null}

                                    <button
                                      type="button"
                                      aria-label="Helpful answer"
                                      onClick={() => void handleFeedback(msg, "up")}
                                      className={`rounded-lg p-1 cursor-pointer ${
                                        msg.feedback?.rating === "up"
                                          ? "bg-emerald-500/20 text-emerald-300"
                                          : "hover:bg-white/[0.06] hover:text-white"
                                      }`}
                                    >
                                      <ThumbsUp className="h-3 w-3" aria-hidden="true" />
                                    </button>
                                    <button
                                      type="button"
                                      aria-label="Unhelpful answer"
                                      onClick={() => void handleFeedback(msg, "down")}
                                      className={`rounded-lg p-1 cursor-pointer ${
                                        msg.feedback?.rating === "down"
                                          ? "bg-rose-500/20 text-rose-300"
                                          : "hover:bg-white/[0.06] hover:text-white"
                                      }`}
                                    >
                                      <ThumbsDown className="h-3 w-3" aria-hidden="true" />
                                    </button>
                                  </div>

                                  <div className="flex items-center gap-2">
                                    {msg.metrics?.graph_expansion_status &&
                                    msg.metrics.graph_expansion_status !==
                                      "disabled" ? (
                                      <Badge
                                        tone={
                                          msg.metrics.graph_expansion_status ===
                                          "applied"
                                            ? "cyan"
                                            : msg.metrics
                                                  .graph_expansion_status ===
                                                  "stale" ||
                                                msg.metrics
                                                  .graph_expansion_status ===
                                                  "unavailable" ||
                                                msg.metrics
                                                  .graph_expansion_status ===
                                                  "failed_fallback"
                                              ? "amber"
                                              : "neutral"
                                        }
                                      >
                                        <Network
                                          className="h-2.5 w-2.5"
                                          aria-hidden="true"
                                        />
                                        {msg.metrics.graph_expansion_status ===
                                        "applied"
                                          ? `Graph +${msg.metrics.graph_expanded_chunk_count ?? 0}`
                                          : `Graph: ${msg.metrics.graph_expansion_status.replaceAll("_", " ")}`}
                                      </Badge>
                                    ) : null}
                                    {msg.metrics ? (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          setExpandedMetricsMsgId(
                                            metricsOpen ? null : msg.id
                                          )
                                        }
                                        className="inline-flex items-center gap-1 rounded-lg bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-slate-300 hover:bg-white/[0.08] cursor-pointer"
                                      >
                                        <Clock className="h-3 w-3 text-cyan-300" aria-hidden="true" />
                                        {msg.metrics.total_duration_ms.toFixed(0)}ms
                                        {metricsOpen ? (
                                          <ChevronUp className="h-3 w-3" aria-hidden="true" />
                                        ) : (
                                          <ChevronDown className="h-3 w-3" aria-hidden="true" />
                                        )}
                                      </button>
                                    ) : null}
                                    <span className="font-mono text-[10px] text-slate-500">
                                      {new Date(msg.created_at).toLocaleTimeString()}
                                    </span>
                                  </div>
                                </div>

                                {/* F. Real Backend Execution Metrics Drawer */}
                                {metricsOpen && msg.metrics ? (
                                  <div className="grid grid-cols-2 gap-2 rounded-xl border border-white/10 bg-[#070B14] p-3 font-mono text-[10px] sm:grid-cols-4">
                                    <div>
                                      <p className="text-slate-500">Provider / Model</p>
                                      <p className="truncate text-cyan-200">
                                        {msg.metrics.llm_provider} · {msg.metrics.llm_model}
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Retrieval Mode</p>
                                      <p className="text-violet-200">
                                        {msg.metrics.retrieval_mode}
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Chunks (Ctx / Ret)</p>
                                      <p className="text-slate-200">
                                        {msg.metrics.context_chunk_count} /{" "}
                                        {msg.metrics.retrieved_chunk_count}
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Tokens (In / Out)</p>
                                      <p className="text-slate-200">
                                        {msg.metrics.token_usage.input_tokens ?? "N/A"} /{" "}
                                        {msg.metrics.token_usage.output_tokens ?? "N/A"}
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Retrieval ms</p>
                                      <p className="text-emerald-200">
                                        {msg.metrics.retrieval_latency_ms.toFixed(1)} ms
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Generation ms</p>
                                      <p className="text-emerald-200">
                                        {msg.metrics.generation_latency_ms.toFixed(1)} ms
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Total ms</p>
                                      <p className="text-white">
                                        {msg.metrics.total_duration_ms.toFixed(1)} ms
                                      </p>
                                    </div>
                                    <div>
                                      <p className="text-slate-500">Est. Cost (USD)</p>
                                      <p className="text-slate-200">
                                        {msg.metrics.estimated_cost_usd !== null
                                          ? `$${msg.metrics.estimated_cost_usd.toFixed(6)}`
                                          : "Unconfigured"}
                                      </p>
                                    </div>
                                    {msg.metrics.graph_expansion_status &&
                                    msg.metrics.graph_expansion_status !==
                                      "disabled" ? (
                                      <>
                                        <div>
                                          <p className="text-slate-500">
                                            Graph Expansion
                                          </p>
                                          <p className="text-cyan-200">
                                            {msg.metrics.graph_expansion_status} (
                                            +{msg.metrics.graph_expanded_chunk_count ?? 0}{" "}
                                            chunks)
                                          </p>
                                        </div>
                                        <div>
                                          <p className="text-slate-500">
                                            Graph Traversal
                                          </p>
                                          <p className="text-slate-200">
                                            {msg.metrics.graph_nodes_visited ?? 0}n /{" "}
                                            {msg.metrics.graph_edges_traversed ?? 0}e ·{" "}
                                            {msg.metrics.graph_traversal_latency_ms !==
                                              null &&
                                            msg.metrics.graph_traversal_latency_ms !==
                                              undefined
                                              ? `${msg.metrics.graph_traversal_latency_ms.toFixed(1)}ms`
                                              : "N/A"}
                                          </p>
                                        </div>
                                        <div className="col-span-2">
                                          <p className="text-slate-500">
                                            Graph Version
                                          </p>
                                          <p className="truncate text-violet-200">
                                            {msg.metrics.graph_version_used ?? "None"}
                                          </p>
                                        </div>
                                        {msg.metrics.graph_warnings &&
                                        msg.metrics.graph_warnings.length > 0 ? (
                                          <div className="col-span-2 sm:col-span-4 rounded-lg border border-amber-400/25 bg-amber-500/10 px-2.5 py-1.5 text-amber-200">
                                            {msg.metrics.graph_warnings.join(" ")}
                                          </div>
                                        ) : null}
                                      </>
                                    ) : null}
                                  </div>
                                ) : null}
                              </>
                            )}
                          </div>

                          {isUser ? (
                            <span className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/10 text-slate-200">
                              <UserIcon className="h-4 w-4" aria-hidden="true" />
                            </span>
                          ) : null}
                        </motion.div>
                      );
                    })}

                    {/* Active Streaming Assistant Bubble */}
                    {isStreaming ? (
                      <div className="flex gap-3">
                        <span className="mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-violet-500/30 to-cyan-500/30 text-cyan-200">
                          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                        </span>
                        <div className="max-w-[88%] flex-1 space-y-2.5 rounded-2xl border border-cyan-400/25 bg-cyan-500/[0.05] px-4 py-3">
                          <div className="flex items-center justify-between gap-2 text-xs text-cyan-200">
                            <span>
                              {streamStageMessage || "Generating grounded response..."}
                            </span>
                            <Button
                              type="button"
                              variant="glass"
                              size="sm"
                              disabled={cancelling}
                              onClick={() => void handleCancel()}
                              className="h-7 border-rose-400/30 text-rose-200 hover:bg-rose-500/15"
                            >
                              <Ban className="h-3 w-3" aria-hidden="true" />
                              {cancelling ? "Stopping..." : "Stop"}
                            </Button>
                          </div>

                          {streamedText ? (
                            <MarkdownAnswer
                              content={streamedText}
                              citations={streamCitations}
                              onSelectCitation={(c) => setSelectedCitation(c)}
                            />
                          ) : null}

                          {streamCitations.length > 0 ? (
                            <div className="flex flex-wrap gap-1.5 border-t border-white/10 pt-2">
                              {streamCitations.map((cite) => (
                                <button
                                  key={`live-${cite.citation_id}`}
                                  type="button"
                                  onClick={() => setSelectedCitation(cite)}
                                  className="inline-flex items-center gap-1 rounded-md border border-cyan-400/25 bg-cyan-500/10 px-2 py-0.5 font-mono text-[10px] text-cyan-200 cursor-pointer"
                                >
                                  [{cite.citation_id}] {cite.file_path}
                                </button>
                              ))}
                            </div>
                          ) : null}

                          {streamMetrics ? (
                            <p className="font-mono text-[10px] text-slate-400">
                              {streamMetrics.llm_provider} · {streamMetrics.llm_model}
                            </p>
                          ) : null}
                        </div>
                      </div>
                    ) : null}

                    {/* Retry Banner if latest run failed */}
                    {!isStreaming &&
                    activeConv?.latest_run &&
                    activeConv.latest_run.status === "FAILED" ? (
                      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-400/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
                        <span>
                          Last run failed ({activeConv.latest_run.error_code}):{" "}
                          {activeConv.latest_run.error_message}
                        </span>
                        <Button
                          type="button"
                          variant="glass"
                          size="sm"
                          onClick={() =>
                            activeConv.latest_run &&
                            void handleRetryRun(activeConv.latest_run.id)
                          }
                          className="h-7 border-rose-300/35 text-rose-100"
                        >
                          <RotateCcw className="h-3 w-3" aria-hidden="true" />
                          Retry Run
                        </Button>
                      </div>
                    ) : null}

                    <div ref={bottomRef} />
                  </>
                )}
              </div>

              {/* D. Multiline Chat Input */}
              <div className="border-t border-white/10 bg-white/[0.02] p-3">
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleSend();
                  }}
                  className="flex items-end gap-2"
                >
                  <textarea
                    rows={2}
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void handleSend();
                      }
                    }}
                    disabled={!selectedRepoId || sending || isStreaming}
                    placeholder={
                      selectedRepo
                        ? `Ask about ${selectedRepo.name}... (Enter to send, Shift+Enter for newline)`
                        : "Select a repository to ask questions..."
                    }
                    className="flex-1 resize-none rounded-xl border border-white/15 bg-[#0A1020] px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-cyan-400/50 focus:outline-none disabled:opacity-50"
                  />
                  <Button
                    type="submit"
                    variant="primary"
                    disabled={
                      !selectedRepoId ||
                      !question.trim() ||
                      sending ||
                      isStreaming
                    }
                    className="h-11 px-4"
                  >
                    {sending ? (
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    ) : (
                      <Send className="h-4 w-4" aria-hidden="true" />
                    )}
                    Send
                  </Button>
                </form>
              </div>
            </GlassCard>

            {/* C. Right Pane: Clickable Source Citation Viewer */}
            {selectedCitation ? (
              <div className="h-[740px] lg:col-span-4">
                <CitationViewerPanel
                  citation={selectedCitation}
                  onClose={() => setSelectedCitation(null)}
                />
              </div>
            ) : null}
          </div>
        )}
      </div>
    </AppShell>
  );
}

export default function ChatPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
          Loading RepoMind AI Chat...
        </div>
      }
    >
      <ChatWorkspaceContent />
    </Suspense>
  );
}
