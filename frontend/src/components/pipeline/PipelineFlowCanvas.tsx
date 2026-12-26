"use client";

import { useMemo } from "react";

import { useTranslations } from "next-intl";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  type Edge,
  type NodeProps,
  type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";

import type {
  FlowNode,
  FlowNodeData,
} from "@/components/pipeline/RagPipelinePage";
import type {
  PipelineNode,
  PipelineNodeStatus,
  PipelineRunGraphResponse,
} from "@/lib/pipeline";

type StatusMeta = {
  badgeClass: string;
  nodeClass: string;
};

const statusMeta: Record<PipelineNodeStatus, StatusMeta> = {
  completed: {
    badgeClass: "bg-app-success-soft text-app-success",
    nodeClass: "border-app-success bg-app-surface",
  },
  running: {
    badgeClass: "bg-app-accent-soft text-app-accent",
    nodeClass: "border-app-accent bg-app-surface shadow-md",
  },
  failed: {
    badgeClass: "bg-app-danger-soft text-app-danger",
    nodeClass: "border-app-danger bg-app-danger-soft",
  },
  skipped: {
    badgeClass: "bg-app-warning-soft text-app-warning",
    nodeClass: "border-app-warning bg-app-warning-soft",
  },
  pending: {
    badgeClass: "bg-app-subtle text-app-ink-subtle",
    nodeClass: "border-app-border bg-white/90",
  },
};

const nodeTypes = {
  pipelineNode: PipelineFlowNode,
} satisfies NodeTypes;

function buildFlowEdges(
  edges: PipelineRunGraphResponse["edges"],
  nodes: PipelineNode[],
): Edge[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return edges.map((edge) => {
    const sourceStatus = byId.get(edge.source)?.status;
    const isQueued = sourceStatus === "pending";
    return {
      id: edge.id,
      source: edge.source,
      target: edge.target,
      type: "smoothstep",
      animated: sourceStatus === "running",
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color: isQueued ? "#bcb8d2" : "#7f79b6",
      },
      style: {
        strokeWidth: 2,
        stroke: isQueued ? "#bcb8d2" : "#7f79b6",
        strokeDasharray: isQueued ? "4 4" : undefined,
      },
    };
  });
}

function PipelineFlowNode({ data, selected }: NodeProps<FlowNode>) {
  const t = useTranslations("pipeline");
  const meta = statusMeta[data.status];

  return (
    <div
      className={`relative w-[250px] rounded-lg border p-3 transition ${meta.nodeClass} ${
        selected ? "ring-app-accent/40 ring-2" : ""
      }`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!bg-app-ink-subtle !h-2 !w-2 !border-0"
      />
      <Handle
        type="source"
        position={Position.Right}
        className="!bg-app-ink-subtle !h-2 !w-2 !border-0"
      />

      <div className="mb-2 flex items-start justify-between gap-2">
        <div>
          <p className="text-app-ink text-base font-semibold">{data.label}</p>
          <p className="text-app-ink-subtle text-[11px] font-semibold tracking-wide uppercase">
            {t(`sections.${data.section}`)}
          </p>
        </div>
        <span
          className={`rounded px-2 py-0.5 text-[10px] font-semibold tracking-wide uppercase ${meta.badgeClass}`}
        >
          {t(`statuses.${data.status}`)}
        </span>
      </div>

      <p className="text-app-ink-muted mb-2 text-xs">{data.description}</p>
      <p
        className="text-app-ink-muted text-[11px]"
        style={{
          fontFamily:
            "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace",
        }}
      >
        {data.duration}
      </p>
    </div>
  );
}

/** React Flow canvas of the pipeline explorer (loaded on demand, R07-03). */
export function PipelineFlowCanvas({
  nodes,
  graphNodes,
  graphEdges,
  onNodeSelect,
}: {
  nodes: FlowNode[];
  graphNodes: PipelineNode[];
  graphEdges: PipelineRunGraphResponse["edges"];
  onNodeSelect: (nodeId: string) => void;
}) {
  const edges = useMemo(
    () => buildFlowEdges(graphEdges, graphNodes),
    [graphEdges, graphNodes],
  );
  return (
    <ReactFlowProvider>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.5}
        maxZoom={1.6}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        onNodeClick={(_, flowNode) => onNodeSelect(flowNode.id)}
        className="h-full w-full bg-transparent"
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#dfdbee" gap={24} size={1} />
        <MiniMap
          pannable
          zoomable
          nodeColor={(flowNode) => {
            const status = (flowNode.data as FlowNodeData).status;
            if (status === "completed") {
              return "#10b981";
            }
            if (status === "running") {
              return "#3b82f6";
            }
            if (status === "failed") {
              return "#f43f5e";
            }
            if (status === "skipped") {
              return "#f59e0b";
            }
            return "#9ca3af";
          }}
        />
        <Controls showInteractive={false} />
      </ReactFlow>
    </ReactFlowProvider>
  );
}
