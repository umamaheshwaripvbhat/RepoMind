"use client";

import { useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  Folder,
  FolderOpen,
  Lock,
} from "lucide-react";
import { cn } from "@/lib/utils";
import type { RepositoryFileItem } from "@/types/repository";

interface TreeNode {
  name: string;
  path: string;
  isDir: boolean;
  file?: RepositoryFileItem;
  children: TreeNode[];
}

function buildFolderTree(files: RepositoryFileItem[]): TreeNode[] {
  const root: TreeNode = { name: "", path: "", isDir: true, children: [] };

  for (const file of files) {
    const parts = file.file_path.split("/").filter(Boolean);
    let current = root;
    let currentPath = "";

    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      currentPath = currentPath ? `${currentPath}/${part}` : part;
      const isLast = i === parts.length - 1;

      let existing = current.children.find(
        (child) => child.name === part && child.isDir === !isLast
      );
      if (!existing) {
        existing = {
          name: part,
          path: currentPath,
          isDir: !isLast,
          file: isLast ? file : undefined,
          children: [],
        };
        current.children.push(existing);
      }
      current = existing;
    }
  }

  const sortNodes = (nodes: TreeNode[]): TreeNode[] =>
    nodes
      .sort((a, b) => {
        if (a.isDir !== b.isDir) return a.isDir ? -1 : 1;
        return a.name.localeCompare(b.name);
      })
      .map((node) => ({
        ...node,
        children: sortNodes(node.children),
      }));

  return sortNodes(root.children);
}

interface FolderTreeProps {
  files: RepositoryFileItem[];
  selectedFileId: string | null;
  onSelectFile: (file: RepositoryFileItem) => void;
}

export function FolderTree({
  files,
  selectedFileId,
  onSelectFile,
}: FolderTreeProps) {
  const tree = useMemo(() => buildFolderTree(files), [files]);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  const toggleDir = (dirPath: string) => {
    setCollapsed((prev) => ({ ...prev, [dirPath]: !prev[dirPath] }));
  };

  const renderNodes = (nodes: TreeNode[], depth: number): React.ReactNode =>
    nodes.map((node) => {
      if (node.isDir) {
        const isClosed = Boolean(collapsed[node.path]);
        return (
          <div key={`dir:${node.path}`}>
            <button
              type="button"
              onClick={() => toggleDir(node.path)}
              style={{ paddingLeft: `${depth * 14 + 8}px` }}
              className="flex w-full items-center gap-1.5 rounded-lg py-1.5 pr-2 text-left text-xs text-slate-300 hover:bg-white/[0.05] hover:text-white cursor-pointer"
            >
              {isClosed ? (
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
              )}
              {isClosed ? (
                <Folder className="h-3.5 w-3.5 shrink-0 text-violet-300/80" aria-hidden="true" />
              ) : (
                <FolderOpen className="h-3.5 w-3.5 shrink-0 text-violet-300" aria-hidden="true" />
              )}
              <span className="truncate font-mono text-[11px] font-medium">{node.name}</span>
            </button>
            {!isClosed ? renderNodes(node.children, depth + 1) : null}
          </div>
        );
      }

      const file = node.file!;
      const isSelected = file.id === selectedFileId;
      return (
        <button
          key={`file:${file.id}`}
          type="button"
          onClick={() => onSelectFile(file)}
          style={{ paddingLeft: `${depth * 14 + 24}px` }}
          className={cn(
            "flex w-full items-center justify-between gap-2 rounded-lg py-1.5 pr-2 text-left text-xs transition-colors cursor-pointer",
            isSelected
              ? "bg-violet-500/20 text-white"
              : file.is_excluded
                ? "text-slate-500 hover:bg-white/[0.03]"
                : "text-slate-300 hover:bg-white/[0.05] hover:text-white"
          )}
        >
          <span className="flex min-w-0 items-center gap-1.5">
            {file.is_excluded ? (
              <Lock className="h-3.5 w-3.5 shrink-0 text-amber-400/70" aria-hidden="true" />
            ) : (
              <FileCode2
                className={cn(
                  "h-3.5 w-3.5 shrink-0",
                  isSelected ? "text-cyan-300" : "text-slate-400"
                )}
                aria-hidden="true"
              />
            )}
            <span className="truncate font-mono text-[11px]">{node.name}</span>
          </span>
          {!file.is_excluded && file.symbol_count > 0 ? (
            <span className="shrink-0 rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
              {file.symbol_count}
            </span>
          ) : null}
        </button>
      );
    });

  if (tree.length === 0) {
    return (
      <p className="px-3 py-6 text-center text-xs text-slate-400">
        No files match your filter.
      </p>
    );
  }

  return <div className="space-y-0.5">{renderNodes(tree, 0)}</div>;
}
