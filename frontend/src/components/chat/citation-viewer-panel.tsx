"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Code2,
  ExternalLink,
  GitCommit,
  Loader2,
  X,
} from "lucide-react";
import { CodeViewer } from "@/components/explorer/code-viewer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { ApiClientError, fetchFileContent } from "@/lib/api";
import type { ChatCitation } from "@/types/chat";
import type { FileContentResponse } from "@/types/parsing";

interface CitationViewerPanelProps {
  citation: ChatCitation;
  onClose: () => void;
}

export function CitationViewerPanel({
  citation,
  onClose,
}: CitationViewerPanelProps) {
  const [fileData, setFileData] = useState<FileContentResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const loadOriginal = async () => {
      if (!citation.file_id) {
        setFileData(null);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        const res = await fetchFileContent(
          citation.repository_id,
          citation.file_id
        );
        if (active) setFileData(res);
      } catch (err) {
        if (active) {
          setFileData(null);
          setError(
            err instanceof ApiClientError
              ? err.message
              : "Original file unavailable; showing cited snippet."
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadOriginal();
    return () => {
      active = false;
    };
  }, [citation]);

  const explorerHref = citation.file_id
    ? `/repos/${citation.repository_id}/explorer?fileId=${citation.file_id}&startLine=${citation.start_line}&endLine=${citation.end_line}`
    : `/repos/${citation.repository_id}/explorer`;

  return (
    <GlassCard className="flex h-full flex-col overflow-hidden border-cyan-400/30 p-0">
      <div className="flex items-start justify-between gap-2 border-b border-white/10 bg-white/[0.03] px-4 py-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="cyan">[{citation.citation_id}]</Badge>
            <span className="truncate font-mono text-xs font-semibold text-white">
              {citation.file_path}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-400">
            <span>
              Lines {citation.start_line}–{citation.end_line}
            </span>
            {citation.symbol_name ? (
              <span className="inline-flex items-center gap-1 text-violet-200">
                <Code2 className="h-3 w-3" aria-hidden="true" />
                {citation.symbol_name}
              </span>
            ) : null}
            {citation.commit_sha ? (
              <span className="inline-flex items-center gap-1">
                <GitCommit className="h-3 w-3" aria-hidden="true" />
                {citation.commit_sha.slice(0, 10)}
              </span>
            ) : null}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <Link
            href={explorerHref}
            className="inline-flex h-7 items-center gap-1 rounded-lg border border-cyan-400/30 bg-cyan-500/15 px-2.5 text-[11px] font-medium text-cyan-100 hover:bg-cyan-500/25"
          >
            Full File
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </Link>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onClose}
            aria-label="Close citation viewer"
            className="h-7 w-7 p-0 text-slate-400 hover:text-white"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
      </div>

      {error ? (
        <div className="flex items-center gap-2 border-b border-amber-400/20 bg-amber-500/10 px-4 py-2 text-[11px] text-amber-200">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      <div className="flex-1 overflow-hidden">
        {loading ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-300" aria-hidden="true" />
            Loading original source file...
          </div>
        ) : fileData ? (
          <CodeViewer
            filePath={fileData.file_path}
            language={fileData.language}
            content={fileData.content}
            secretsRedactedCount={fileData.secrets_redacted_count}
            highlightRange={{
              startLine: citation.start_line,
              endLine: citation.end_line,
            }}
          />
        ) : (
          <div className="h-full overflow-auto bg-[#060A13] p-4 font-mono text-xs leading-relaxed">
            {citation.snippet.split("\n").map((line, i) => (
              <div key={i} className="flex gap-3 bg-cyan-500/10 px-2">
                <span className="w-9 shrink-0 select-none text-right tabular-nums text-cyan-300/80">
                  {citation.start_line + i}
                </span>
                <span className="whitespace-pre text-slate-100">
                  {line || " "}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </GlassCard>
  );
}
