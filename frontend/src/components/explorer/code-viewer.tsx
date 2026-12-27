"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, Link2, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface HighlightRange {
  startLine: number;
  endLine: number;
}

interface CodeViewerProps {
  filePath: string;
  language: string;
  content: string;
  secretsRedactedCount: number;
  highlightRange: HighlightRange | null;
  onSelectLine?: (lineNumber: number) => void;
}

const KEYWORDS_BY_LANG: Record<string, ReadonlySet<string>> = {
  python: new Set([
    "def",
    "class",
    "return",
    "import",
    "from",
    "as",
    "if",
    "elif",
    "else",
    "for",
    "while",
    "try",
    "except",
    "finally",
    "with",
    "async",
    "await",
    "yield",
    "raise",
    "pass",
    "None",
    "True",
    "False",
    "and",
    "or",
    "not",
    "in",
    "is",
    "lambda",
  ]),
  javascript: new Set([
    "function",
    "class",
    "const",
    "let",
    "var",
    "return",
    "import",
    "export",
    "default",
    "from",
    "if",
    "else",
    "for",
    "while",
    "try",
    "catch",
    "finally",
    "async",
    "await",
    "new",
    "extends",
    "true",
    "false",
    "null",
    "undefined",
    "throw",
    "typeof",
  ]),
  typescript: new Set([
    "function",
    "class",
    "interface",
    "type",
    "enum",
    "const",
    "let",
    "var",
    "return",
    "import",
    "export",
    "default",
    "from",
    "if",
    "else",
    "for",
    "while",
    "try",
    "catch",
    "finally",
    "async",
    "await",
    "new",
    "extends",
    "implements",
    "readonly",
    "public",
    "private",
    "protected",
    "true",
    "false",
    "null",
    "undefined",
    "throw",
    "as",
  ]),
};

const TOKEN_REGEX =
  /(\[REDACTED_SECRET\]|\/\/.*$|#.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b|@[A-Za-z_][A-Za-z0-9_.]*)/gm;

function renderHighlightedLine(line: string, language: string): React.ReactNode {
  if (!line) return " ";
  const keywords =
    KEYWORDS_BY_LANG[language] ?? KEYWORDS_BY_LANG.typescript;
  const isPython = language === "python";
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;

  TOKEN_REGEX.lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = TOKEN_REGEX.exec(line)) !== null) {
    const token = match[0];
    const start = match.index;

    // Ignore # comments in JS/TS and // comments in Python
    if (token.startsWith("#") && !isPython) {
      continue;
    }
    if (token.startsWith("//") && isPython) {
      continue;
    }

    if (start > lastIndex) {
      nodes.push(line.slice(lastIndex, start));
    }

    let cls = "";
    if (token === "[REDACTED_SECRET]") {
      cls =
        "rounded bg-amber-500/20 px-1 font-semibold text-amber-200 border border-amber-400/35";
    } else if (token.startsWith("//") || token.startsWith("#")) {
      cls = "text-slate-500 italic";
    } else if (
      token.startsWith('"') ||
      token.startsWith("'") ||
      token.startsWith("`")
    ) {
      cls = "text-emerald-300";
    } else if (token.startsWith("@")) {
      cls = "text-amber-300";
    } else if (/^\d/.test(token)) {
      cls = "text-cyan-300";
    } else if (keywords.has(token)) {
      cls = "text-violet-300 font-medium";
    } else if (/^[A-Z][A-Za-z0-9_]*$/.test(token)) {
      cls = "text-sky-300";
    }

    if (cls) {
      nodes.push(
        <span key={keyIdx++} className={cls}>
          {token}
        </span>
      );
    } else {
      nodes.push(token);
    }

    lastIndex = start + token.length;
  }

  if (lastIndex < line.length) {
    nodes.push(line.slice(lastIndex));
  }
  return nodes;
}

export function CodeViewer({
  filePath,
  language,
  content,
  secretsRedactedCount,
  highlightRange,
  onSelectLine,
}: CodeViewerProps) {
  const [copiedCode, setCopiedCode] = useState(false);
  const [copiedCitation, setCopiedCitation] = useState(false);
  const lineRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const lines = useMemo(() => content.split("\n"), [content]);

  useEffect(() => {
    if (!highlightRange) return;
    const target = lineRefs.current[highlightRange.startLine];
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [highlightRange, filePath]);

  const citationLabel = highlightRange
    ? `${filePath}:L${highlightRange.startLine}-L${highlightRange.endLine}`
    : `${filePath}:L1-L${lines.length}`;

  const handleCopyCode = async () => {
    const snippet = highlightRange
      ? lines
          .slice(highlightRange.startLine - 1, highlightRange.endLine)
          .join("\n")
      : content;
    await navigator.clipboard.writeText(snippet);
    setCopiedCode(true);
    setTimeout(() => setCopiedCode(false), 1800);
  };

  const handleCopyCitation = async () => {
    await navigator.clipboard.writeText(citationLabel);
    setCopiedCitation(true);
    setTimeout(() => setCopiedCitation(false), 1800);
  };

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#060A13]/95">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-[#0B1222]/90 px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate font-mono text-xs font-medium text-slate-100">
            {filePath}
          </span>
          <Badge tone="cyan">{language}</Badge>
          {secretsRedactedCount > 0 ? (
            <Badge tone="amber">
              <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              {secretsRedactedCount} redacted
            </Badge>
          ) : null}
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleCopyCitation()}
            className="h-7 px-2.5 font-mono text-[11px]"
          >
            {copiedCitation ? (
              <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
            ) : (
              <Link2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
            )}
            {copiedCitation ? "Citation Copied" : citationLabel.split("/").pop()}
          </Button>
          <Button
            type="button"
            variant="glass"
            size="sm"
            onClick={() => void handleCopyCode()}
            className="h-7 px-2.5 text-[11px]"
          >
            {copiedCode ? (
              <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
            ) : (
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {copiedCode
              ? "Copied"
              : highlightRange
                ? "Copy Selection"
                : "Copy File"}
          </Button>
        </div>
      </div>

      {/* Scrollable Code Surface */}
      <div className="flex-1 overflow-auto py-3 font-mono text-xs leading-6">
        {lines.map((line, index) => {
          const lineNumber = index + 1;
          const isHighlighted =
            highlightRange !== null &&
            lineNumber >= highlightRange.startLine &&
            lineNumber <= highlightRange.endLine;

          return (
            <div
              key={lineNumber}
              ref={(el) => {
                lineRefs.current[lineNumber] = el;
              }}
              onClick={() => onSelectLine?.(lineNumber)}
              className={cn(
                "flex min-w-max cursor-pointer px-2 transition-colors",
                isHighlighted
                  ? "border-l-2 border-cyan-400 bg-violet-500/15"
                  : "border-l-2 border-transparent hover:bg-white/[0.03]"
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "mr-4 w-10 shrink-0 select-none text-right tabular-nums",
                  isHighlighted ? "text-cyan-300 font-semibold" : "text-slate-600"
                )}
              >
                {lineNumber}
              </span>
              <span className="whitespace-pre text-slate-200">
                {renderHighlightedLine(line, language)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
