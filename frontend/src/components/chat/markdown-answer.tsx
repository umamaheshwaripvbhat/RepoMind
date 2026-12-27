"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import type { ChatCitation } from "@/types/chat";

interface MarkdownAnswerProps {
  content: string;
  citations: ChatCitation[];
  onSelectCitation: (citation: ChatCitation) => void;
}

interface ParsedBlock {
  type: "code" | "text";
  language?: string;
  content: string;
}

function splitMarkdownBlocks(raw: string): ParsedBlock[] {
  const blocks: ParsedBlock[] = [];
  const fenceRe = /```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fenceRe.exec(raw)) !== null) {
    if (match.index > lastIndex) {
      blocks.push({ type: "text", content: raw.slice(lastIndex, match.index) });
    }
    blocks.push({
      type: "code",
      language: match[1] || "text",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < raw.length) {
    blocks.push({ type: "text", content: raw.slice(lastIndex) });
  }
  return blocks;
}

function CodeBlock({
  language,
  code,
}: {
  language: string;
  code: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className="my-2.5 overflow-hidden rounded-xl border border-white/10 bg-[#050912]">
      <div className="flex items-center justify-between border-b border-white/10 bg-white/[0.03] px-3 py-1.5">
        <span className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
          {language}
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] text-slate-300 hover:bg-white/[0.08] hover:text-white cursor-pointer"
        >
          {copied ? (
            <Check className="h-3 w-3 text-emerald-300" aria-hidden="true" />
          ) : (
            <Copy className="h-3 w-3" aria-hidden="true" />
          )}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-slate-200">
        <code>{code}</code>
      </pre>
    </div>
  );
}

/**
 * Renders assistant Markdown strictly as safe React JSX nodes (zero raw HTML injection)
 * and turns validated `[E1]` citation tokens into interactive clickable badges.
 */
export function MarkdownAnswer({
  content,
  citations,
  onSelectCitation,
}: MarkdownAnswerProps) {
  const citationMap = new Map(citations.map((c) => [c.citation_id, c]));
  const blocks = splitMarkdownBlocks(content);

  const renderInline = (text: string, keyPrefix: string): React.ReactNode[] => {
    // Split on inline code, bold, and [E1] citations
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[E\d+\])/g;
    const parts = text.split(tokenRe);
    return parts.map((part, idx) => {
      const k = `${keyPrefix}-${idx}`;
      if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
        return (
          <code
            key={k}
            className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono text-[11px] text-cyan-200"
          >
            {part.slice(1, -1)}
          </code>
        );
      }
      if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
        return (
          <strong key={k} className="font-semibold text-white">
            {part.slice(2, -2)}
          </strong>
        );
      }
      const citeMatch = /^\[(E\d+)\]$/.exec(part);
      if (citeMatch) {
        const cid = citeMatch[1];
        const matched = citationMap.get(cid);
        if (matched) {
          return (
            <button
              key={k}
              type="button"
              onClick={() => onSelectCitation(matched)}
              title={`${matched.file_path}:L${matched.start_line}-L${matched.end_line}`}
              className="mx-0.5 inline-flex items-center rounded-md border border-cyan-400/40 bg-cyan-500/15 px-1.5 py-0.5 align-baseline font-mono text-[10px] font-semibold text-cyan-200 transition-colors hover:bg-cyan-500/30 cursor-pointer"
            >
              {cid}
            </button>
          );
        }
        return (
          <span
            key={k}
            className="mx-0.5 inline-flex rounded bg-white/[0.06] px-1 font-mono text-[10px] text-slate-400"
          >
            {part}
          </span>
        );
      }
      return <span key={k}>{part}</span>;
    });
  };

  return (
    <div className="space-y-2.5 text-sm leading-[1.65] text-slate-200">
      {blocks.map((block, bIdx) => {
        if (block.type === "code") {
          return (
            <CodeBlock
              key={`code-${bIdx}`}
              language={block.language || "text"}
              code={block.content}
            />
          );
        }

        const lines = block.content.split("\n");
        return (
          <div key={`txt-${bIdx}`} className="space-y-1.5">
            {lines.map((line, lIdx) => {
              const trimmed = line.trim();
              if (!trimmed) return null;
              if (trimmed.startsWith("### ")) {
                return (
                  <h4
                    key={lIdx}
                    className="pt-1 font-heading text-sm font-semibold text-white"
                  >
                    {renderInline(trimmed.slice(4), `${bIdx}-${lIdx}`)}
                  </h4>
                );
              }
              if (trimmed.startsWith("## ")) {
                return (
                  <h3
                    key={lIdx}
                    className="pt-1 font-heading text-base font-semibold text-white"
                  >
                    {renderInline(trimmed.slice(3), `${bIdx}-${lIdx}`)}
                  </h3>
                );
              }
              if (/^[-*]\s+/.test(trimmed)) {
                return (
                  <div key={lIdx} className="flex items-start gap-2 pl-2">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400" />
                    <p className="flex-1">
                      {renderInline(trimmed.replace(/^[-*]\s+/, ""), `${bIdx}-${lIdx}`)}
                    </p>
                  </div>
                );
              }
              if (/^\d+\.\s+/.test(trimmed)) {
                const m = /^(\d+\.)\s+(.*)$/.exec(trimmed);
                if (m) {
                  return (
                    <div key={lIdx} className="flex items-start gap-2 pl-2">
                      <span className="font-mono text-xs font-semibold text-violet-300">
                        {m[1]}
                      </span>
                      <p className="flex-1">
                        {renderInline(m[2], `${bIdx}-${lIdx}`)}
                      </p>
                    </div>
                  );
                }
              }
              return (
                <p key={lIdx}>{renderInline(trimmed, `${bIdx}-${lIdx}`)}</p>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}
