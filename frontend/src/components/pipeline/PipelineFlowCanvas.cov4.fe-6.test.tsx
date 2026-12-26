import { render, screen } from "@testing-library/react";
import type { ComponentType, ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { PipelineFlowCanvas } from "@/components/pipeline/PipelineFlowCanvas";
import type { FlowNodeData } from "@/components/pipeline/RagPipelinePage";

type NodeProps = { data: FlowNodeData; selected: boolean };

const captured = vi.hoisted(() => ({
  nodeTypes: null as null | Record<string, unknown>,
}));

vi.mock("@xyflow/react", () => ({
  ReactFlow: ({ nodeTypes }: { nodeTypes: Record<string, unknown> }) => {
    captured.nodeTypes = nodeTypes;
    return null;
  },
  ReactFlowProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  Background: () => null,
  Controls: () => null,
  MiniMap: () => null,
  Handle: () => null,
  MarkerType: { ArrowClosed: "ArrowClosed" },
  Position: { Left: "left", Right: "right" },
}));

const DATA: FlowNodeData = {
  label: "Rerank",
  description: "Orders the retrieved chunks.",
  duration: "120 ms",
  status: "running",
  section: "query",
};

function nodeComponent(): ComponentType<NodeProps> {
  render(
    <PipelineFlowCanvas
      nodes={[]}
      graphNodes={[]}
      graphEdges={[]}
      onNodeSelect={vi.fn()}
    />,
  );
  return captured.nodeTypes?.pipelineNode as ComponentType<NodeProps>;
}

describe("PipelineFlowCanvas node card", () => {
  it("shows the node details and rings only a selected node", () => {
    const Node = nodeComponent();
    const view = render(<Node data={DATA} selected />);

    expect(screen.getByText("Rerank")).toBeInTheDocument();
    expect(screen.getByText("Query")).toBeInTheDocument();
    expect(screen.getByText("Processing")).toBeInTheDocument();
    expect(
      screen.getByText("Orders the retrieved chunks."),
    ).toBeInTheDocument();
    expect(screen.getByText("120 ms")).toBeInTheDocument();
    const card = view.container.firstElementChild as HTMLElement;
    expect(card.className).toContain("ring-2");
    expect(card.className).toContain("border-app-accent");

    view.rerender(<Node data={DATA} selected={false} />);
    expect(card.className).not.toContain("ring-2");
  });
});
