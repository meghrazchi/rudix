import { describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchPipelineNodeDetail: vi.fn(async () => ({ node_id: "n" })),
  resolvePipelineRun: vi.fn(async () => ({ pipeline_run_id: "r" })),
  fetchPipelineRunGraph: vi.fn(async () => ({ pipeline_run_id: "g" })),
}));
vi.mock("@/lib/api/pipeline", () => api);

import {
  fallbackChatPipelineGraph,
  fallbackEvaluationPipelineGraph,
  fallbackPipelineGraph,
  fetchPipelineNodeDetail,
  fetchPipelineRunGraph,
  resolvePipelineRun,
} from "@/lib/pipeline";

describe("pipeline facade", () => {
  it("delegates node detail with options", async () => {
    const opts = { token: "t", organizationId: "o" };
    await expect(fetchPipelineNodeDetail("r", "n", opts)).resolves.toEqual({
      node_id: "n",
    });
    expect(api.fetchPipelineNodeDetail).toHaveBeenCalledWith("r", "n", opts);
  });

  it("delegates run resolution with default options", async () => {
    await expect(
      resolvePipelineRun({ run_type: "chat.answer" }),
    ).resolves.toEqual({
      pipeline_run_id: "r",
    });
    expect(api.resolvePipelineRun).toHaveBeenCalledWith(
      { run_type: "chat.answer" },
      {},
    );
  });

  it("delegates graph fetch", async () => {
    await fetchPipelineRunGraph("run-1");
    expect(api.fetchPipelineRunGraph).toHaveBeenCalledWith("run-1", {});
  });

  it("fills seed defaults on fallback graph nodes", () => {
    const retrieve = fallbackChatPipelineGraph.nodes.find(
      (n) => n.id === "build-prompt",
    )!;
    expect(retrieve.metrics).toEqual({});
    expect(retrieve.description).toBeNull();
    expect(fallbackPipelineGraph.nodes[0].metrics).toEqual({
      throughput: "3.4 MB/s",
    });
    expect(fallbackEvaluationPipelineGraph.edges).toHaveLength(4);
  });
});
