import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { PipelineFlowCanvas } from "@/components/pipeline/PipelineFlowCanvas";
import type { PipelineNode, PipelineNodeStatus } from "@/lib/pipeline";

type CapturedEdge = {
  id: string;
  animated: boolean;
  markerEnd: { color: string };
  style: { stroke: string; strokeDasharray?: string };
};

const captured = vi.hoisted(() => ({
  edges: [] as unknown[],
  onNodeClick: null as null | ((event: unknown, node: { id: string }) => void),
  nodeColor: null as null | ((node: { data: { status: string } }) => string),
}));

vi.mock("@xyflow/react", () => ({
  ReactFlow: ({
    edges,
    onNodeClick,
    children,
  }: {
    edges: unknown[];
    onNodeClick: (event: unknown, node: { id: string }) => void;
    children?: ReactNode;
  }) => {
    captured.edges = edges;
    captured.onNodeClick = onNodeClick;
    return <div>{children}</div>;
  },
  ReactFlowProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  Background: () => null,
  Controls: () => null,
  MiniMap: ({
    nodeColor,
  }: {
    nodeColor: (node: { data: { status: string } }) => string;
  }) => {
    captured.nodeColor = nodeColor;
    return null;
  },
  Handle: () => null,
  MarkerType: { ArrowClosed: "ArrowClosed" },
  Position: { Left: "left", Right: "right" },
}));

function node(id: string, status: PipelineNodeStatus): PipelineNode {
  return {
    id,
    label: id,
    section: "query",
    status,
    description: null,
    started_at: null,
    completed_at: null,
    duration_ms: null,
    metrics: {},
  };
}

describe("PipelineFlowCanvas", () => {
  it("styles edges from the source node status", () => {
    render(
      <PipelineFlowCanvas
        nodes={[]}
        graphNodes={[node("run", "running"), node("wait", "pending")]}
        graphEdges={[
          { id: "e-running", source: "run", target: "wait" },
          { id: "e-queued", source: "wait", target: "run" },
        ]}
        onNodeSelect={vi.fn()}
      />,
    );

    const [running, queued] = captured.edges as CapturedEdge[];
    expect(running).toMatchObject({
      id: "e-running",
      animated: true,
      markerEnd: { color: "#7f79b6" },
      style: { stroke: "#7f79b6" },
    });
    expect(running.style.strokeDasharray).toBeUndefined();
    expect(queued).toMatchObject({
      id: "e-queued",
      animated: false,
      markerEnd: { color: "#bcb8d2" },
      style: { stroke: "#bcb8d2", strokeDasharray: "4 4" },
    });
  });

  it("colours minimap nodes by status", () => {
    render(
      <PipelineFlowCanvas
        nodes={[]}
        graphNodes={[]}
        graphEdges={[]}
        onNodeSelect={vi.fn()}
      />,
    );

    const colors = ["completed", "running", "failed", "skipped", "pending"].map(
      (status) => captured.nodeColor?.({ data: { status } }),
    );

    expect(colors).toEqual([
      "#10b981",
      "#3b82f6",
      "#f43f5e",
      "#f59e0b",
      "#9ca3af",
    ]);
  });

  it("reports the clicked node id", () => {
    const onNodeSelect = vi.fn();
    render(
      <PipelineFlowCanvas
        nodes={[]}
        graphNodes={[]}
        graphEdges={[]}
        onNodeSelect={onNodeSelect}
      />,
    );

    captured.onNodeClick?.({}, { id: "rerank" });

    expect(onNodeSelect).toHaveBeenCalledWith("rerank");
  });
});
