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
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertTriangle,
  FlaskConical,
  Flame,
  GitCommit,
  Layers,
} from "lucide-react";
import type {
  ImpactGraphEdgeView,
  ImpactGraphNodeView,
} from "@/types/impact";

interface ImpactFlowNodeData extends Record<string, unknown> {
  impactNode: ImpactGraphNodeView;
  isSelected: boolean;
}

type ImpactFlowNode = Node<ImpactFlowNodeData, "impactNode">;

const ROLE_STYLES: Record<
  string,
  { border: string; bg: string; badge: string; label: string; minimap: string }
> = {
  seed: {
    border: "border-cyan-400/70",
    bg: "bg-cyan-500/15",
    badge: "text-cyan-200",
    label: "CHANGED",
    minimap: "#22d3ee",
  },
  direct: {
    border: "border-rose-400/60",
    bg: "bg-rose-500/12",
    badge: "text-rose-200",
    label: "DIRECT",
    minimap: "#fb7185",
  },
  indirect: {
    border: "border-violet-400/50",
    bg: "bg-violet-500/12",
    badge: "text-violet-200",
    label: "INDIRECT",
    minimap: "#a78bfa",
  },
  test: {
    border: "border-emerald-400/55",
    bg: "bg-emerald-500/12",
    badge: "text-emerald-200",
    label: "TEST",
    minimap: "#34d399",
  },
  unresolved: {
    border: "border-amber-400/55 border-dashed",
    bg: "bg-amber-500/10",
    badge: "text-amber-200",
    label: "UNRESOLVED",
    minimap: "#fbbf24",
  },
};

function RoleIcon({ role }: { role: string }) {
  const cls = "h-3.5 w-3.5 shrink-0";
  if (role === "seed") return <GitCommit className={cls} aria-hidden="true" />;
  if (role === "direct") return <Flame className={cls} aria-hidden="true" />;
  if (role === "test") return <FlaskConical className={cls} aria-hidden="true" />;
  if (role === "unresolved") return <AlertTriangle className={cls} aria-hidden="true" />;
  return <Layers className={cls} aria-hidden="true" />;
}

function ImpactNodeCard({ data }: NodeProps<ImpactFlowNode>) {
  const { impactNode, isSelected } = data;
  const style = ROLE_STYLES[impactNode.role] ?? ROLE_STYLES.indirect;

  return (
    <div
      className={`w-[230px] rounded-xl border px-3 py-2.5 backdrop-blur-md transition-all ${
        style.border
      } ${style.bg} ${
        isSelected
          ? "ring-2 ring-cyan-300/80 shadow-lg shadow-cyan-950/60"
          : "hover:border-white/30"
      }`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2 !w-2 !border-0 !bg-slate-400/70"
      />
      <div className="flex items-center justify-between gap-2">
        <span
          className={`inline-flex items-center gap-1 font-mono text-[10px] font-semibold uppercase ${style.badge}`}
        >
          <RoleIcon role={impactNode.role} />
          {style.label}
        </span>
        <span className="font-mono text-[10px] text-slate-400">
          {impactNode.impact_level ?? impactNode.node_type}
        </span>
      </div>
      <p
        className="mt-1 truncate font-mono text-xs font-semibold text-white"
        title={impactNode.qualified_name}
      >
        {impactNode.name}
      </p>
      <div className="mt-0.5 flex items-center justify-between gap-2 text-[10px] text-slate-400">
        <span className="truncate font-mono">{impactNode.file_path ?? "—"}</span>
        {impactNode.impact_score !== null ? (
          <span className="shrink-0 font-mono tabular-nums text-cyan-200">
            {impactNode.impact_score.toFixed(0)}
          </span>
        ) : null}
      </div>
      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-0 !bg-slate-400/70"
      />
    </div>
  );
}

const NODE_TYPES = { impactNode: ImpactNodeCard };

interface ImpactGraphCanvasProps {
  nodes: ImpactGraphNodeView[];
  edges: ImpactGraphEdgeView[];
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  onSelectNode: (node: ImpactGraphNodeView) => void;
  onSelectEdge: (edge: ImpactGraphEdgeView) => void;
}

function ImpactGraphInner({
  nodes,
  edges,
  selectedNodeId,
  selectedEdgeId,
  onSelectNode,
  onSelectEdge,
}: ImpactGraphCanvasProps) {
  const { fitView } = useReactFlow();

  const computedNodes: ImpactFlowNode[] = useMemo(() => {
    const byDepth = new Map<number, ImpactGraphNodeView[]>();
    for (const n of nodes) {
      const col = Math.max(0, n.depth);
      const list = byDepth.get(col) ?? [];
      list.push(n);
      byDepth.set(col, list);
    }

    const positioned: ImpactFlowNode[] = [];
    const sortedDepths = Array.from(byDepth.keys()).sort((a, b) => a - b);
    for (const depth of sortedDepths) {
      const bucket = byDepth.get(depth) ?? [];
      bucket.sort((a, b) => (b.impact_score ?? 0) - (a.impact_score ?? 0));
      bucket.forEach((item, rowIdx) => {
        positioned.push({
          id: item.id,
          type: "impactNode",
          position: { x: depth * 290, y: rowIdx * 112 },
          initialWidth: 230,
          initialHeight: 78,
          data: {
            impactNode: item,
            isSelected: item.id === selectedNodeId,
          },
        });
      });
    }
    return positioned;
  }, [nodes, selectedNodeId]);

  const computedEdges: Edge[] = useMemo(() => {
    return edges.map((e) => {
      const isSelected = e.id === selectedEdgeId;
      const isInferred =
        e.resolution_method.startsWith("inferred") ||
        e.resolution_method.startsWith("unresolved");
      const stroke = isSelected
        ? "#22d3ee"
        : e.relation_type === "CALLS"
          ? "#34d399"
          : e.relation_type === "IMPORTS"
            ? "#38bdf8"
            : e.relation_type === "INHERITS"
              ? "#fbbf24"
              : "#a78bfa";

      return {
        id: e.id,
        source: e.target_node_id, // Show left-to-right propagation: Changed Seed -> Dependent
        target: e.source_node_id,
        label: e.relation_type,
        animated: isSelected,
        style: {
          stroke,
          strokeWidth: isSelected ? 2.5 : 1.5,
          strokeDasharray: isInferred ? "5 4" : undefined,
        },
        labelStyle: {
          fill: "#cbd5e1",
          fontSize: 10,
          fontFamily: "var(--font-mono)",
        },
        labelBgStyle: {
          fill: "#0A1020",
          fillOpacity: 0.9,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: stroke,
        },
        data: { impactEdge: e },
      };
    });
  }, [edges, selectedEdgeId]);

  const [flowNodes, setFlowNodes, onNodesChange] =
    useNodesState<ImpactFlowNode>(computedNodes);
  const [flowEdges, setFlowEdges, onEdgesChange] =
    useEdgesState<Edge>(computedEdges);

  useEffect(() => {
    setFlowNodes(computedNodes);
  }, [computedNodes, setFlowNodes]);

  useEffect(() => {
    setFlowEdges(computedEdges);
  }, [computedEdges, setFlowEdges]);

  useEffect(() => {
    if (flowNodes.length > 0) {
      const timer = setTimeout(() => {
        void fitView({ padding: 0.2, duration: 200 });
      }, 60);
      return () => clearTimeout(timer);
    }
  }, [flowNodes.length, fitView]);

  return (
    <div className="h-[460px] w-full overflow-hidden rounded-2xl border border-white/10 bg-[#060A13]">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        nodeTypes={NODE_TYPES}
        onNodeClick={(_ev, node) => {
          const found = nodes.find((n) => n.id === node.id);
          if (found) onSelectNode(found);
        }}
        onEdgeClick={(_ev, edge) => {
          const found = edges.find((e) => e.id === edge.id);
          if (found) onSelectEdge(found);
        }}
        fitView
        minZoom={0.25}
        maxZoom={1.75}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="rgba(148,163,184,0.12)" gap={20} />
        <Controls className="!border-white/15 !bg-[#0A1020]/90 !text-slate-200" />
        <MiniMap
          nodeColor={(n) => {
            const role = (n.data as ImpactFlowNodeData | undefined)?.impactNode?.role ?? "indirect";
            return ROLE_STYLES[role]?.minimap ?? "#a78bfa";
          }}
          maskColor="rgba(7,11,20,0.75)"
          className="!border-white/15 !bg-[#0A1020]/90"
        />
      </ReactFlow>
    </div>
  );
}

export function ImpactGraphCanvas(props: ImpactGraphCanvasProps) {
  return (
    <ReactFlowProvider>
      <ImpactGraphInner {...props} />
    </ReactFlowProvider>
  );
}
