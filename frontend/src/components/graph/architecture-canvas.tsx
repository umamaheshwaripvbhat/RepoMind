"use client";

import { useEffect, useMemo } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Box,
  Braces,
  FileCode2,
  FolderGit2,
  FunctionSquare,
  GitFork,
  Layers,
  Shapes,
} from "lucide-react";
import type {
  GraphEdge,
  GraphNode,
  GraphNodeType,
  GraphRelationshipType,
} from "@/types/graph";

interface ArchitectureNodeData extends Record<string, unknown> {
  graphNode: GraphNode;
  isSelected: boolean;
  isCenter: boolean;
}

type ArchitectureFlowNode = Node<ArchitectureNodeData, "archNode">;

const NODE_STYLE_MAP: Record<
  GraphNodeType,
  { border: string; bg: string; badge: string; minimap: string; tier: number }
> = {
  repository: {
    border: "border-cyan-400/50",
    bg: "bg-cyan-500/12",
    badge: "text-cyan-200",
    minimap: "#22d3ee",
    tier: 0,
  },
  module: {
    border: "border-violet-400/45",
    bg: "bg-violet-500/12",
    badge: "text-violet-200",
    minimap: "#a78bfa",
    tier: 1,
  },
  file: {
    border: "border-sky-400/40",
    bg: "bg-sky-500/10",
    badge: "text-sky-200",
    minimap: "#38bdf8",
    tier: 2,
  },
  class: {
    border: "border-amber-400/45",
    bg: "bg-amber-500/10",
    badge: "text-amber-200",
    minimap: "#fbbf24",
    tier: 3,
  },
  interface: {
    border: "border-teal-400/45",
    bg: "bg-teal-500/10",
    badge: "text-teal-200",
    minimap: "#2dd4bf",
    tier: 3,
  },
  type: {
    border: "border-fuchsia-400/45",
    bg: "bg-fuchsia-500/10",
    badge: "text-fuchsia-200",
    minimap: "#e879f9",
    tier: 3,
  },
  function: {
    border: "border-emerald-400/45",
    bg: "bg-emerald-500/10",
    badge: "text-emerald-200",
    minimap: "#34d399",
    tier: 4,
  },
  method: {
    border: "border-indigo-400/45",
    bg: "bg-indigo-500/10",
    badge: "text-indigo-200",
    minimap: "#818cf8",
    tier: 4,
  },
};

const EDGE_COLOR_MAP: Record<GraphRelationshipType, string> = {
  CONTAINS: "#475569",
  DEFINES: "#64748b",
  IMPORTS: "#38bdf8",
  EXPORTS: "#a78bfa",
  CALLS: "#34d399",
  INHERITS: "#fbbf24",
  REFERENCES: "#c084fc",
};

function NodeTypeIcon({ type }: { type: GraphNodeType }) {
  const cls = "h-3.5 w-3.5 shrink-0";
  switch (type) {
    case "repository":
      return <FolderGit2 className={cls} aria-hidden="true" />;
    case "module":
      return <Layers className={cls} aria-hidden="true" />;
    case "file":
      return <FileCode2 className={cls} aria-hidden="true" />;
    case "class":
      return <Box className={cls} aria-hidden="true" />;
    case "interface":
      return <Shapes className={cls} aria-hidden="true" />;
    case "type":
      return <Braces className={cls} aria-hidden="true" />;
    case "method":
      return <GitFork className={cls} aria-hidden="true" />;
    default:
      return <FunctionSquare className={cls} aria-hidden="true" />;
  }
}

function ArchitectureNodeCard({ data }: NodeProps<ArchitectureFlowNode>) {
  const { graphNode, isSelected, isCenter } = data;
  const style = NODE_STYLE_MAP[graphNode.node_type] ?? NODE_STYLE_MAP.file;

  return (
    <div
      className={`w-[220px] rounded-xl border px-3 py-2.5 backdrop-blur-md transition-all ${
        style.border
      } ${style.bg} ${
        isSelected
          ? "ring-2 ring-cyan-300/80 shadow-lg shadow-cyan-950/60"
          : isCenter
            ? "ring-1 ring-violet-300/70"
            : "hover:border-white/30"
      }`}
    >
      <Handle
        type="target"
        position={Position.Top}
        className="!h-2 !w-2 !border-0 !bg-slate-400/70"
      />
      <div className="flex items-center justify-between gap-2">
        <span
          className={`inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider ${style.badge}`}
        >
          <NodeTypeIcon type={graphNode.node_type} />
          {graphNode.node_type}
        </span>
        {graphNode.language ? (
          <span className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
            {graphNode.language}
          </span>
        ) : null}
      </div>
      <p
        className="mt-1 truncate font-heading text-xs font-medium text-white"
        title={graphNode.qualified_name}
      >
        {graphNode.name}
      </p>
      {graphNode.file_path ? (
        <p
          className="mt-0.5 truncate font-mono text-[10px] text-slate-400"
          title={graphNode.file_path}
        >
          {graphNode.file_path}
          {graphNode.start_line ? `:L${graphNode.start_line}` : ""}
        </p>
      ) : null}
      <Handle
        type="source"
        position={Position.Bottom}
        className="!h-2 !w-2 !border-0 !bg-slate-400/70"
      />
    </div>
  );
}

const NODE_TYPES = { archNode: ArchitectureNodeCard };

/**
 * Deterministic architectural tier layout:
 * Places nodes cleanly in horizontal bands ordered by depth (when focused on a neighborhood)
 * or architectural layer (Repository -> Module -> File -> Class/Interface/Type -> Function/Method),
 * avoiding random overlap and handling disconnected components gracefully.
 */
function computeDeterministicLayout(
  nodes: GraphNode[],
  depthByNodeId?: Record<string, number>
): Map<string, { x: number; y: number }> {
  const buckets = new Map<number, GraphNode[]>();
  const useDepth = depthByNodeId && Object.keys(depthByNodeId).length > 0;

  for (const node of nodes) {
    const row = useDepth
      ? (depthByNodeId[node.id] ?? 3)
      : (NODE_STYLE_MAP[node.node_type]?.tier ?? 2);
    const list = buckets.get(row) ?? [];
    list.push(node);
    buckets.set(row, list);
  }

  const sortedRows = Array.from(buckets.keys()).sort((a, b) => a - b);
  const positions = new Map<string, { x: number; y: number }>();
  const COL_GAP = 256;
  const ROW_GAP = 138;
  const MAX_PER_ROW = 7;

  let currentY = 40;
  for (const rowKey of sortedRows) {
    const rowNodes = (buckets.get(rowKey) ?? []).sort((a, b) =>
      a.qualified_name.localeCompare(b.qualified_name)
    );
    const subRows = Math.ceil(rowNodes.length / MAX_PER_ROW);
    for (let s = 0; s < subRows; s += 1) {
      const slice = rowNodes.slice(s * MAX_PER_ROW, (s + 1) * MAX_PER_ROW);
      const totalWidth = (slice.length - 1) * COL_GAP;
      const startX = -totalWidth / 2;
      slice.forEach((n, idx) => {
        positions.set(n.id, {
          x: Math.round(startX + idx * COL_GAP),
          y: Math.round(currentY),
        });
      });
      currentY += ROW_GAP;
    }
    currentY += 28;
  }

  return positions;
}

interface ArchitectureCanvasProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  centerNodeId: string | null;
  depthByNodeId?: Record<string, number>;
  onSelectNode: (node: GraphNode) => void;
  onExpandNode: (node: GraphNode) => void;
  onSelectEdge: (edge: GraphEdge) => void;
}

function InnerCanvas({
  nodes,
  edges,
  selectedNodeId,
  selectedEdgeId,
  centerNodeId,
  depthByNodeId,
  onSelectNode,
  onExpandNode,
  onSelectEdge,
}: ArchitectureCanvasProps) {
  const { fitView } = useReactFlow();

  const layoutMap = useMemo(
    () => computeDeterministicLayout(nodes, depthByNodeId),
    [nodes, depthByNodeId]
  );

  const flowNodes: ArchitectureFlowNode[] = useMemo(
    () =>
      nodes.map((n) => ({
        id: n.id,
        type: "archNode",
        position: layoutMap.get(n.id) ?? { x: 0, y: 0 },
        data: {
          graphNode: n,
          isSelected: n.id === selectedNodeId,
          isCenter: n.id === centerNodeId,
        },
      })),
    [nodes, layoutMap, selectedNodeId, centerNodeId]
  );

  const flowEdges: Edge[] = useMemo(
    () =>
      edges.map((e) => {
        const color = EDGE_COLOR_MAP[e.relation_type] ?? "#64748b";
        const isSelected = e.id === selectedEdgeId;
        const isInferred =
          e.confidence < 0.8 || e.resolution_method.startsWith("inferred");
        return {
          id: e.id,
          source: e.source_node_id,
          target: e.target_node_id,
          label: e.relation_type,
          animated: isSelected,
          labelStyle: {
            fill: isSelected ? "#e2e8f0" : "#94a3b8",
            fontSize: 9,
            fontFamily: "var(--font-mono)",
          },
          labelBgStyle: {
            fill: "#070B14",
            fillOpacity: 0.85,
          },
          style: {
            stroke: isSelected ? "#22d3ee" : color,
            strokeWidth: isSelected ? 2.4 : 1.4,
            strokeDasharray: isInferred ? "5 4" : undefined,
          },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: isSelected ? "#22d3ee" : color,
            width: 14,
            height: 14,
          },
          data: { graphEdge: e },
        };
      }),
    [edges, selectedEdgeId]
  );

  const nodeLookup = useMemo(
    () => new Map(nodes.map((n) => [n.id, n])),
    [nodes]
  );
  const edgeLookup = useMemo(
    () => new Map(edges.map((e) => [e.id, e])),
    [edges]
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      void fitView({ padding: 0.16, duration: 220 });
    }, 60);
    return () => clearTimeout(timer);
  }, [nodes.length, centerNodeId, fitView]);

  return (
    <ReactFlow
      nodes={flowNodes}
      edges={flowEdges}
      nodeTypes={NODE_TYPES}
      fitView
      minZoom={0.2}
      maxZoom={1.8}
      proOptions={{ hideAttribution: true }}
      onNodeClick={(_ev, node) => {
        const target = nodeLookup.get(node.id);
        if (target) onSelectNode(target);
      }}
      onNodeDoubleClick={(_ev, node) => {
        const target = nodeLookup.get(node.id);
        if (target) onExpandNode(target);
      }}
      onEdgeClick={(_ev, edge) => {
        const target = edgeLookup.get(edge.id);
        if (target) onSelectEdge(target);
      }}
      className="bg-[#070B14]"
    >
      <Background color="#1e293b" gap={22} size={1} />
      <Controls
        showInteractive={false}
        className="!border !border-white/15 !bg-[#0A1020] !text-slate-200 [&>button]:!border-white/10 [&>button]:!bg-[#0A1020] [&>button]:!text-slate-200 [&>button:hover]:!bg-white/10"
      />
      <MiniMap
        pannable
        zoomable
        nodeColor={(node) => {
          const data = node.data as ArchitectureNodeData | undefined;
          const nt = data?.graphNode?.node_type ?? "file";
          return NODE_STYLE_MAP[nt]?.minimap ?? "#38bdf8";
        }}
        maskColor="rgba(7, 11, 20, 0.72)"
        className="!border !border-white/15 !bg-[#0A1020]"
      />
    </ReactFlow>
  );
}

export function ArchitectureCanvas(props: ArchitectureCanvasProps) {
  return (
    <ReactFlowProvider>
      <InnerCanvas {...props} />
    </ReactFlowProvider>
  );
}
