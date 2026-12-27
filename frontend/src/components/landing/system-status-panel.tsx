"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Cpu,
  Database,
  RefreshCw,
  Server,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { checkBackendConnectivity } from "@/lib/api";
import type { ConnectivitySnapshot, DependencyCheck } from "@/types/system";

function renderStatusBadge(check: DependencyCheck | undefined, loading: boolean) {
  if (loading) {
    return <Badge tone="neutral">Checking...</Badge>;
  }
  if (!check) {
    return (
      <Badge tone="rose">
        <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
        Unreachable
      </Badge>
    );
  }
  if (check.status === "ok") {
    return (
      <Badge tone="emerald">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
        Connected
      </Badge>
    );
  }
  return (
    <Badge tone="amber">
      <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
      Not Ready
    </Badge>
  );
}

export function SystemStatusPanel() {
  const [snapshot, setSnapshot] = useState<ConnectivitySnapshot | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const runCheck = useCallback(async () => {
    setLoading(true);
    const result = await checkBackendConnectivity();
    setSnapshot(result);
    setLoading(false);
  }, []);

  useEffect(() => {
    void runCheck();
  }, [runCheck]);

  const isFullyReady = snapshot?.readiness?.status === "ready";
  const apiReachable = snapshot?.health?.status === "ok";

  const services = [
    {
      name: "FastAPI Backend",
      icon: Server,
      check: apiReachable
        ? ({
            status: "ok",
            latency_ms: snapshot?.roundtripMs ?? null,
            version: snapshot?.health?.version ?? null,
          } satisfies DependencyCheck)
        : undefined,
      meta: apiReachable
        ? `v${snapshot?.health?.version} · ${snapshot?.health?.environment}`
        : snapshot?.apiBaseUrl ?? "http://localhost:8000",
    },
    {
      name: "PostgreSQL 16",
      icon: Database,
      check: snapshot?.readiness?.checks?.database,
      meta:
        snapshot?.readiness?.checks?.database?.latency_ms != null
          ? `${snapshot.readiness.checks.database.latency_ms} ms ping`
          : snapshot?.readiness?.checks?.database?.detail ??
            "Relational + Vector store",
    },
    {
      name: "pgvector Extension",
      icon: Sparkles,
      check: snapshot?.readiness?.checks?.pgvector,
      meta: snapshot?.readiness?.checks?.pgvector?.version
        ? `Extension v${snapshot.readiness.checks.pgvector.version}`
        : snapshot?.readiness?.checks?.pgvector?.detail ??
          "Initialized via Alembic 0001",
    },
    {
      name: "Redis 7 & Celery Worker",
      icon: Cpu,
      check:
        snapshot?.readiness?.checks?.redis?.status === "ok" &&
        snapshot?.readiness?.checks?.celery?.status === "ok"
          ? snapshot.readiness.checks.celery
          : snapshot?.readiness?.checks?.redis?.status === "error"
            ? snapshot.readiness.checks.redis
            : snapshot?.readiness?.checks?.celery,
      meta: snapshot?.readiness?.checks
        ? `Redis: ${snapshot.readiness.checks.redis?.status ?? "unknown"} · Workers: ${snapshot.readiness.checks.celery?.workers ?? 0}`
        : "Broker, SSE Streams & Background Tasks",
    },
  ];

  return (
    <GlassCard className="p-6 sm:p-8">
      <div className="flex flex-col gap-4 border-b border-white/10 pb-6 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <Activity className="h-5 w-5 text-cyan-300" aria-hidden="true" />
            <h3 className="font-heading text-lg font-medium tracking-[-0.015em] text-white">
              Live Infrastructure &amp; Backend Connectivity
            </h3>
            {loading ? (
              <Badge tone="neutral">Probing endpoints...</Badge>
            ) : isFullyReady ? (
              <Badge tone="emerald">All Systems Ready</Badge>
            ) : apiReachable ? (
              <Badge tone="amber">API Online · Dependencies Degraded</Badge>
            ) : (
              <Badge tone="rose">Backend Offline</Badge>
            )}
          </div>
          <p className="text-sm text-slate-400">
            Live verification against{" "}
            <code className="font-mono text-xs text-cyan-200">
              GET /api/v1/health
            </code>{" "}
            and{" "}
            <code className="font-mono text-xs text-cyan-200">
              GET /api/v1/ready
            </code>
            {snapshot
              ? ` · Last checked ${new Date(snapshot.checkedAt).toLocaleTimeString()} (${snapshot.roundtripMs} ms)`
              : ""}
          </p>
        </div>

        <Button
          type="button"
          variant="glass"
          size="md"
          onClick={() => void runCheck()}
          disabled={loading}
        >
          <RefreshCw
            className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          {loading ? "Checking..." : "Re-check Connectivity"}
        </Button>
      </div>

      <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {services.map((service) => {
          const Icon = service.icon;
          return (
            <div
              key={service.name}
              className="flex flex-col justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.03] p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-violet-300">
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <span className="font-heading text-sm font-medium text-white">
                    {service.name}
                  </span>
                </div>
              </div>
              <div className="flex flex-col gap-2">
                <div>{renderStatusBadge(service.check, loading)}</div>
                <p className="text-xs leading-relaxed text-slate-400">
                  {service.meta}
                </p>
              </div>
            </div>
          );
        })}
      </div>

      {snapshot?.readiness?.runtime ? (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-[#070B14]/70 px-4 py-3 text-xs text-slate-300">
          <span>
            Configured Embedding:{" "}
            <strong className="font-mono text-cyan-200">
              {snapshot.readiness.runtime.embedding_model} (
              {snapshot.readiness.runtime.embedding_dim}d)
            </strong>
          </span>
          <span>
            LLM Router:{" "}
            <strong className="font-mono text-violet-200">
              {snapshot.readiness.runtime.llm_primary_provider}
            </strong>{" "}
            primary ·{" "}
            <strong className="font-mono text-slate-200">
              {snapshot.readiness.runtime.llm_fallback_provider}
            </strong>{" "}
            fallback
          </span>
        </div>
      ) : null}

      {snapshot?.error ? (
        <div
          role="status"
          className="mt-5 rounded-xl border border-rose-400/25 bg-rose-500/10 p-4 text-xs leading-relaxed text-rose-200"
        >
          <p className="font-medium">{snapshot.error}</p>
          <p className="mt-1 text-rose-200/80">
            Start the local stack with{" "}
            <code className="rounded bg-black/30 px-1.5 py-0.5 font-mono">
              docker compose up --build
            </code>{" "}
            and click <strong>Re-check Connectivity</strong>.
          </p>
        </div>
      ) : null}
    </GlassCard>
  );
}
