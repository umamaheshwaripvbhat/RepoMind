"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Cpu,
  Loader2,
  Save,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { AIModelsVideoHero } from "@/components/settings/ai-models-video-hero";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ApiClientError,
  fetchChatConfiguration,
  updateChatConfiguration,
} from "@/lib/api";
import type {
  ChatConfiguration,
  FallbackProviderSetting,
  LLMProviderName,
} from "@/types/chat";
import type { RetrievalMode } from "@/types/search";

export default function AIProviderSettingsPage() {
  const { activeWorkspace } = useAuth();
  const [config, setConfig] = useState<ChatConfiguration | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [defaultProvider, setDefaultProvider] =
    useState<LLMProviderName>("gemini");
  const [fallbackProvider, setFallbackProvider] =
    useState<FallbackProviderSetting>("ollama");
  const [defaultModel, setDefaultModel] = useState("");
  const [defaultMode, setDefaultMode] =
    useState<RetrievalMode>("hybrid_reranked");
  const [defaultTopK, setDefaultTopK] = useState(6);
  const [defaultCandidateLimit, setDefaultCandidateLimit] = useState(30);
  const [defaultBudget, setDefaultBudget] = useState(4500);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const loadConfig = useCallback(async () => {
    if (!activeWorkspace) return;
    setLoading(true);
    setErrorMessage(null);
    try {
      const data = await fetchChatConfiguration(activeWorkspace.id);
      setConfig(data);
      setDefaultProvider(data.default_provider);
      setFallbackProvider(data.fallback_provider);
      setDefaultModel(data.default_model ?? "");
      setDefaultMode(data.default_retrieval_mode);
      setDefaultTopK(data.default_top_k);
      setDefaultCandidateLimit(data.default_candidate_limit);
      setDefaultBudget(data.default_context_token_budget);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load AI provider settings."
      );
    } finally {
      setLoading(false);
    }
  }, [activeWorkspace]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorkspace) return;
    setErrorMessage(null);
    setSuccessMessage(null);
    setSaving(true);
    try {
      const updated = await updateChatConfiguration({
        workspace_id: activeWorkspace.id,
        default_provider: defaultProvider,
        fallback_provider: fallbackProvider,
        default_model: defaultModel.trim() || undefined,
        default_retrieval_mode: defaultMode,
        default_top_k: defaultTopK,
        default_candidate_limit: defaultCandidateLimit,
        default_context_token_budget: defaultBudget,
      });
      setConfig(updated);
      setSuccessMessage("Workspace AI provider & retrieval defaults saved.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Failed to save workspace AI defaults."
      );
    } finally {
      setSaving(false);
    }
  };

  const configuredProvidersCount = config
    ? config.providers.filter((p) => p.configured).length
    : 0;
  const activeModelLabel =
    defaultModel.trim() ||
    config?.providers.find((p) => p.provider === defaultProvider)
      ?.default_model ||
    "gemini-3.5-flash-lite";

  return (
    <AppShell>
      <div className="mx-auto max-w-5xl space-y-6">
        <AIModelsVideoHero
          configuredCount={configuredProvidersCount}
          totalProviders={config?.providers.length ?? 3}
          activeModelLabel={activeModelLabel}
        />

        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link
            href="/settings"
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-cyan-200"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back to Account Settings
          </Link>
          <Link
            href="/chat"
            className="inline-flex h-9 items-center gap-2 rounded-xl border border-cyan-400/35 bg-cyan-500/15 px-4 text-xs font-medium text-cyan-100 hover:bg-cyan-500/25"
          >
            Open AI Chat
          </Link>
        </div>

        {errorMessage ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{errorMessage}</span>
          </div>
        ) : null}

        {successMessage ? (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3.5 text-xs text-emerald-200"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{successMessage}</span>
          </div>
        ) : null}

        {loading || !config ? (
          <GlassCard className="flex items-center gap-2 p-8 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
            Loading provider status...
          </GlassCard>
        ) : (
          <>
            {/* Provider Availability Cards */}
            <div id="provider-cards" className="scroll-mt-24 grid gap-4 md:grid-cols-3">
              {config.providers.map((item) => (
                <GlassCard key={item.provider} className="space-y-3 p-5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 font-heading text-sm font-semibold text-white">
                      <Cpu className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                      {item.display_name}
                    </span>
                    <Badge tone={item.configured ? "emerald" : "amber"}>
                      {item.configured ? "Configured" : "Not Configured"}
                    </Badge>
                  </div>

                  <p className="font-mono text-xs text-violet-200">
                    Model: {item.default_model ?? "Not configured"}
                  </p>

                  <div className="flex flex-wrap gap-1.5">
                    {item.is_default ? <Badge tone="cyan">Default</Badge> : null}
                    {item.is_fallback ? (
                      <Badge tone="violet">Pre-Token Fallback</Badge>
                    ) : null}
                  </div>

                  <p className="flex items-start gap-1.5 text-xs text-slate-400">
                    {item.configured ? (
                      <ShieldCheck
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300"
                        aria-hidden="true"
                      />
                    ) : (
                      <AlertTriangle
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300"
                        aria-hidden="true"
                      />
                    )}
                    <span>{item.status_message}</span>
                  </p>
                </GlassCard>
              ))}
            </div>

            {/* Workspace Defaults Form */}
            <GlassCard id="workspace-defaults" className="scroll-mt-24 p-6">
              <form onSubmit={(e) => void handleSave(e)} className="space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
                  <div>
                    <h2 className="font-heading text-base font-semibold text-white">
                      Workspace Chat Defaults ({activeWorkspace?.name})
                    </h2>
                    <p className="text-xs text-slate-400">
                      {config.can_edit_defaults
                        ? "You have Admin/Owner access to update defaults for this workspace."
                        : "Read-only view. Workspace Admins or Owners can modify defaults."}
                    </p>
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label
                      htmlFor="default-provider"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Default LLM Provider
                    </label>
                    <select
                      id="default-provider"
                      value={defaultProvider}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) => {
                        const next = e.target.value as LLMProviderName;
                        setDefaultProvider(next);
                        const match = config.providers.find(
                          (p) => p.provider === next
                        );
                        setDefaultModel(match?.default_model ?? "");
                      }}
                      className="h-10 w-full rounded-xl border border-white/15 bg-[#0A1020] px-3 text-sm text-white disabled:opacity-60"
                    >
                      <option value="gemini">Google Gemini (Default)</option>
                      <option value="openai">OpenAI</option>
                      <option value="ollama">Local Ollama</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="fallback-provider"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Pre-First-Token Fallback Provider
                    </label>
                    <select
                      id="fallback-provider"
                      value={fallbackProvider}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) =>
                        setFallbackProvider(
                          e.target.value as FallbackProviderSetting
                        )
                      }
                      className="h-10 w-full rounded-xl border border-white/15 bg-[#0A1020] px-3 text-sm text-white disabled:opacity-60"
                    >
                      <option value="ollama">Local Ollama</option>
                      <option value="openai">OpenAI</option>
                      <option value="gemini">Google Gemini</option>
                      <option value="none">Disabled (No Fallback)</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="default-model"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Default Model Name
                    </label>
                    <Input
                      id="default-model"
                      value={defaultModel}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) => setDefaultModel(e.target.value)}
                      placeholder="e.g., gemini-3.5-flash-lite"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="default-mode"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Default Retrieval Mode
                    </label>
                    <select
                      id="default-mode"
                      value={defaultMode}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) =>
                        setDefaultMode(e.target.value as RetrievalMode)
                      }
                      className="h-10 w-full rounded-xl border border-white/15 bg-[#0A1020] px-3 text-sm text-white disabled:opacity-60"
                    >
                      <option value="hybrid_reranked">Hybrid + Rerank</option>
                      <option value="hybrid">Hybrid (RRF)</option>
                      <option value="vector">Vector Only</option>
                      <option value="bm25">BM25S Only</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="default-topk"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Default Top-K Chunks
                    </label>
                    <Input
                      id="default-topk"
                      type="number"
                      min={1}
                      max={20}
                      value={defaultTopK}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) =>
                        setDefaultTopK(Number(e.target.value) || 6)
                      }
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="default-budget"
                      className="block text-xs font-medium text-slate-300"
                    >
                      Default Context Token Budget
                    </label>
                    <Input
                      id="default-budget"
                      type="number"
                      min={500}
                      max={32000}
                      step={500}
                      value={defaultBudget}
                      disabled={!config.can_edit_defaults || saving}
                      onChange={(e) =>
                        setDefaultBudget(Number(e.target.value) || 4500)
                      }
                    />
                  </div>
                </div>

                {config.can_edit_defaults ? (
                  <div className="flex justify-end pt-2">
                    <Button type="submit" variant="primary" disabled={saving}>
                      {saving ? (
                        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      ) : (
                        <Save className="h-4 w-4" aria-hidden="true" />
                      )}
                      {saving ? "Saving..." : "Save Defaults"}
                    </Button>
                  </div>
                ) : null}
              </form>
            </GlassCard>
          </>
        )}
      </div>
    </AppShell>
  );
}
