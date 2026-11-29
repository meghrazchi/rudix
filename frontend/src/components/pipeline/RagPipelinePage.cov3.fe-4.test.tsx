import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RagPipelinePage } from "@/components/pipeline/RagPipelinePage";
import { normalizeApiError } from "@/lib/api/errors";
import {
  fallbackPipelineGraph,
  fetchPipelineNodeDetail,
  fetchPipelineRunGraph,
  resolvePipelineRun,
  type PipelineNodeDetailResponse,
  type PipelineRunGraphResponse,
  type PipelineRunResolveResponse,
} from "@/lib/pipeline";

const mockNavigation = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
}));

const flow = vi.hoisted(() => ({
  edges: [] as Array<{ id: string; source: string; target: string }>,
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => mockNavigation.searchParams,
}));

vi.mock("@xyflow/react", () => {
  const ReactFlow = ({
    nodes,
    edges,
    onNodeClick,
  }: {
    nodes: Array<{ id: string; data: { label: string } }>;
    edges: Array<{ id: string; source: string; target: string }>;
    onNodeClick?: (_event: unknown, node: { id: string }) => void;
  }) => {
    flow.edges = edges;
    return (
      <div data-testid="react-flow">
        {nodes.map((node) => (
          <button
            key={node.id}
            type="button"
            onClick={() => onNodeClick?.({}, node)}
          >
            {node.data.label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => onNodeClick?.({}, { id: "not-in-graph" })}
        >
          ghost-node
        </button>
      </div>
    );
  };

  return {
    ReactFlow,
    ReactFlowProvider: ({ children }: { children: ReactNode }) => (
      <>{children}</>
    ),
    Background: () => null,
    Controls: () => null,
    MiniMap: () => null,
    Handle: () => null,
    MarkerType: { ArrowClosed: "ArrowClosed" },
    Position: { Left: "left", Right: "right" },
  };
});

vi.mock("@/lib/pipeline", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/pipeline")>("@/lib/pipeline");
  return {
    ...actual,
    fetchPipelineRunGraph: vi.fn(),
    fetchPipelineNodeDetail: vi.fn(),
    resolvePipelineRun: vi.fn(),
  };
});

const mockedGraph = vi.mocked(fetchPipelineRunGraph);
const mockedNode = vi.mocked(fetchPipelineNodeDetail);
const mockedResolve = vi.mocked(resolvePipelineRun);

const SAMPLE_MESSAGE =
  "Showing sample graph. Enter a run ID to load backend data.";
const RESOLVING_MESSAGE = "Resolving pipeline run from linked resource…";

const loadedGraph: PipelineRunGraphResponse = {
  pipeline_run_id: "run-1",
  pipeline_type: "chat.answer",
  status: "completed",
  nodes: [
    {
      id: "retrieve",
      label: "Retrieve",
      section: "query",
      description: null,
      started_at: null,
      completed_at: null,
      status: "completed",
      duration_ms: 12,
      metrics: {},
    },
  ],
  edges: [],
};

function apiError(status: number, requestId?: string) {
  return normalizeApiError({
    status,
    payload: { detail: "internal detail" },
    requestId,
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function loadRun(runId = "run-1") {
  const user = userEvent.setup();
  await user.type(screen.getByPlaceholderText("Pipeline run ID"), runId);
  await user.click(screen.getByRole("button", { name: "Load Run" }));
  return user;
}

beforeEach(() => {
  mockNavigation.searchParams = new URLSearchParams();
  flow.edges = [];
  mockedGraph.mockReset();
  mockedNode.mockReset();
  mockedResolve.mockReset();
  mockedGraph.mockResolvedValue(loadedGraph);
});

describe("RagPipelinePage graph normalisation", () => {
  it("fills in missing node fields and drops dangling edges", async () => {
    mockedGraph.mockResolvedValue({
      pipeline_run_id: "run-n",
      pipeline_type: "all",
      status: "completed",
      nodes: [
        { label: "No Id", section: "ingestion", status: "failed" },
        { id: "b", label: "Bee", section: "evaluation" },
      ],
      edges: [
        { source: "node-1" },
        { target: "b" },
        { source: "node-1", target: "ghost" },
        { source: "node-1", target: "b" },
      ],
    } as unknown as PipelineRunGraphResponse);
    render(<RagPipelinePage />);
    await loadRun("run-n");

    expect(
      await screen.findByRole("button", { name: "No Id" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "No Id" })).toBeInTheDocument();
    expect(screen.getByText("Type: all")).toBeInTheDocument();
    expect(
      flow.edges.map(({ id, source, target }) => [id, source, target]),
    ).toEqual([["edge-4", "node-1", "b"]]);
  });

  it("shows the empty state when the payload has no usable fields", async () => {
    mockedGraph.mockResolvedValue({
      nodes: null,
      edges: "broken",
    } as unknown as PipelineRunGraphResponse);
    render(<RagPipelinePage />);
    await loadRun("run-empty");

    expect(
      await screen.findByText("No nodes match the current document filter."),
    ).toBeInTheDocument();
    expect(screen.getByText("Run: run-empty")).toBeInTheDocument();
    expect(screen.getByText("Type: document.process")).toBeInTheDocument();
    expect(screen.getByText("Status: unknown")).toBeInTheDocument();
  });

  it("filters nodes by the document filter text", async () => {
    const user = userEvent.setup();
    render(<RagPipelinePage />);
    await screen.findByRole("button", { name: "Extract" });
    const filter = screen.getByPlaceholderText("Document filter");

    await user.type(filter, "THROUGHPUT");
    expect(screen.getByRole("button", { name: "Upload" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Extract" }),
    ).not.toBeInTheDocument();
    expect(flow.edges).toEqual([]);

    await user.clear(filter);
    await user.type(filter, "zzz-no-match");
    expect(
      screen.getByText("No nodes match the current document filter."),
    ).toBeInTheDocument();

    await user.clear(filter);
    await user.type(filter, "   ");
    expect(screen.getByRole("button", { name: "Extract" })).toBeInTheDocument();
    expect(flow.edges).toHaveLength(fallbackPipelineGraph.edges.length);
  });
});

describe("RagPipelinePage graph loading", () => {
  it("falls back to sample data when the graph request fails", async () => {
    mockedGraph.mockRejectedValue(apiError(500));
    render(<RagPipelinePage />);
    await loadRun();

    expect(
      await screen.findByText(
        "Could not load backend run graph. Fallback sample data is displayed.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Status: running")).toBeInTheDocument();
  });

  it("clears the forbidden banner when refreshing without a run id", async () => {
    mockedGraph.mockRejectedValue(apiError(403));
    render(<RagPipelinePage />);
    const user = await loadRun();
    await screen.findByRole("heading", { name: "Action blocked" });

    await user.clear(screen.getByPlaceholderText("Pipeline run ID"));
    await user.click(screen.getByRole("button", { name: "Refresh" }));

    expect(
      screen.queryByRole("heading", { name: "Action blocked" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText(SAMPLE_MESSAGE)).toBeInTheDocument();
    expect(mockedGraph).toHaveBeenCalledTimes(1);
  });

  it("disables both controls and reloads from Refresh", async () => {
    const first = deferred<PipelineRunGraphResponse>();
    mockedGraph.mockReturnValueOnce(first.promise);
    render(<RagPipelinePage />);
    const user = await loadRun();

    expect(screen.getByRole("button", { name: "Loading…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeDisabled();
    await act(async () => first.resolve(loadedGraph));

    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(mockedGraph).toHaveBeenCalledTimes(2));
    expect(mockedGraph).toHaveBeenLastCalledWith("run-1");
  });
});

describe("RagPipelinePage node detail", () => {
  async function openLoadedRun() {
    render(<RagPipelinePage />);
    const user = await loadRun();
    await screen.findByText("Status: completed");
    const node = await screen.findByRole("button", { name: "Retrieve" });
    return { user, node };
  }

  it("renders backend node detail after a loading indicator", async () => {
    const pending = deferred<PipelineNodeDetailResponse>();
    mockedNode.mockReturnValue(pending.promise);
    const { user, node } = await openLoadedRun();

    await user.click(node);
    expect(screen.getByText("Loading node detail…")).toBeInTheDocument();
    expect(screen.queryByText("No logs available.")).not.toBeInTheDocument();

    await act(async () =>
      pending.resolve({
        node_id: "retrieve",
        title: "Retrieval detail",
        description: "Vector search step",
        status: "failed",
        inputs: {
          top_k: 5,
          rerank: true,
          filters: { org: "a" },
          missing: null,
          query: "alpha",
        },
        outputs: {},
        config: {},
        logs: ["line one", 42 as unknown as string],
        error_message: "Vector store timeout",
        error_details: {},
        metrics: {},
        started_at: "2026-01-01T00:00:00Z",
        completed_at: "2026-01-01T00:00:01Z",
        duration_ms: 1500,
      }),
    );

    expect(mockedNode).toHaveBeenCalledWith("run-1", "retrieve");
    expect(
      screen.getByRole("heading", { name: "Retrieval detail" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(
      screen.getByText(`${(1500).toLocaleString()} ms`),
    ).toBeInTheDocument();
    expect(screen.getByText("2026-01-01T00:00:00Z")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("true")).toBeInTheDocument();
    expect(screen.getByText('{"org":"a"}')).toBeInTheDocument();
    expect(screen.getByText("alpha")).toBeInTheDocument();
    expect(screen.getByText("- line one")).toBeInTheDocument();
    expect(screen.getByText("- 42")).toBeInTheDocument();
    expect(screen.getByText("Vector store timeout")).toBeInTheDocument();
    expect(screen.queryByText("Loading node detail…")).not.toBeInTheDocument();
  });

  it("uses the graph node values when the detail payload is empty", async () => {
    mockedNode.mockResolvedValue({} as unknown as PipelineNodeDetailResponse);
    const { user, node } = await openLoadedRun();

    await user.click(node);
    await waitFor(() =>
      expect(
        screen.queryByText("Loading node detail…"),
      ).not.toBeInTheDocument(),
    );

    expect(mockedNode).toHaveBeenCalledWith("run-1", "retrieve");
    expect(
      screen.getByRole("heading", { name: "Retrieve" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Success")).toBeInTheDocument();
    expect(screen.getByText("No logs available.")).toBeInTheDocument();
    expect(screen.queryByText("Error")).not.toBeInTheDocument();
    // inputs, outputs, config and metrics are all empty
    expect(screen.getAllByText("No data.")).toHaveLength(4);
  });

  it.each([
    [403, "You do not have permission to inspect this node detail."],
    [401, "Your session is not valid. Sign in again."],
    [
      500,
      "Node detail is unavailable for this run. Showing a best-effort preview.",
    ],
  ])("maps a %i node error to a safe message", async (status, message) => {
    mockedNode.mockRejectedValue(apiError(status, "node-req-1"));
    const { user, node } = await openLoadedRun();

    await user.click(node);

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Retrieve" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("internal detail")).not.toBeInTheDocument();
    expect(screen.queryByText("node-req-1") !== null).toBe(status === 403);
  });

  it("ignores clicks for nodes that are not in the graph", async () => {
    const { user } = await openLoadedRun();

    await user.click(screen.getByRole("button", { name: "ghost-node" }));

    expect(mockedNode).not.toHaveBeenCalled();
    expect(
      screen.getByRole("heading", { name: "Retrieve" }),
    ).toBeInTheDocument();
  });
});

describe("RagPipelinePage deep links", () => {
  it.each([
    ["chat.answer", "chat.answer"],
    ["mystery.type", "all"],
  ])(
    "resolves a linked resource with pipeline type %s",
    async (resolvedType, selected) => {
      mockNavigation.searchParams = new URLSearchParams({
        chat_message_id: "msg-1",
        evaluation_run_id: "eval-1",
      });
      mockedResolve.mockResolvedValue({
        pipeline_run_id: "run-1",
        pipeline_type: resolvedType,
        status: "completed",
      });
      render(<RagPipelinePage />);

      await waitFor(() => expect(mockedGraph).toHaveBeenCalledWith("run-1"));
      expect(screen.getByText("Chat message: msg-1")).toBeInTheDocument();
      expect(screen.getByText("Evaluation run: eval-1")).toBeInTheDocument();
      expect(screen.getByRole("combobox")).toHaveValue(selected);
      expect(screen.getByPlaceholderText("Pipeline run ID")).toHaveValue(
        "run-1",
      );
    },
  );

  it.each([
    [401, "Your session is not valid. Sign in again."],
    [
      500,
      "Could not resolve the pipeline run from this link. Enter a run ID to inspect the graph.",
    ],
  ])("reports a %i resolve failure", async (status, message) => {
    mockNavigation.searchParams = new URLSearchParams({ document_id: "d-1" });
    mockedResolve.mockRejectedValue(apiError(status));
    render(<RagPipelinePage />);

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText(RESOLVING_MESSAGE)).not.toBeInTheDocument();
    expect(mockedGraph).not.toHaveBeenCalled();
  });

  it("shows the forbidden state when resolution is denied", async () => {
    mockNavigation.searchParams = new URLSearchParams({ document_id: "d-1" });
    mockedResolve.mockRejectedValue(apiError(403, "resolve-req-9"));
    render(<RagPipelinePage />);

    expect(
      await screen.findByRole("heading", { name: "Action blocked" }),
    ).toBeInTheDocument();
    expect(screen.getByText("resolve-req-9")).toBeInTheDocument();
    expect(screen.queryByText(RESOLVING_MESSAGE)).not.toBeInTheDocument();
  });

  it("does not load a graph when unmounted before resolution", async () => {
    mockNavigation.searchParams = new URLSearchParams({ document_id: "d-1" });
    const pending = deferred<PipelineRunResolveResponse>();
    mockedResolve.mockReturnValue(pending.promise);
    const { unmount } = render(<RagPipelinePage />);

    unmount();
    await act(async () =>
      pending.resolve({
        pipeline_run_id: "run-late",
        pipeline_type: "chat.answer",
        status: "completed",
      }),
    );

    expect(mockedGraph).not.toHaveBeenCalled();
  });

  it("ignores a resolve failure that arrives after unmount", async () => {
    mockNavigation.searchParams = new URLSearchParams({ document_id: "d-1" });
    const pending = deferred<PipelineRunResolveResponse>();
    mockedResolve.mockReturnValue(pending.promise);
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});
    const { unmount } = render(<RagPipelinePage />);

    unmount();
    await act(async () => pending.reject(apiError(500)));

    expect(consoleError).not.toHaveBeenCalled();
    expect(mockedGraph).not.toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it("loads the resolved run for a link that carries a run type", async () => {
    mockNavigation.searchParams = new URLSearchParams({
      run_type: "evaluation.run",
      evaluation_run_id: "eval-1",
    });
    const pending = deferred<PipelineRunResolveResponse>();
    mockedResolve.mockReturnValue(pending.promise);
    render(<RagPipelinePage />);

    await waitFor(() =>
      expect(screen.getByRole("combobox")).toHaveValue("evaluation.run"),
    );
    await act(async () =>
      pending.resolve({
        pipeline_run_id: "run-eval",
        pipeline_type: "evaluation.run",
        status: "completed",
      }),
    );

    await waitFor(() => expect(mockedGraph).toHaveBeenCalledWith("run-eval"));
  });

  it("drops a resolution once the link has changed", async () => {
    mockNavigation.searchParams = new URLSearchParams({ document_id: "d-1" });
    const pending = deferred<PipelineRunResolveResponse>();
    mockedResolve.mockReturnValue(pending.promise);
    const { rerender } = render(<RagPipelinePage />);

    mockNavigation.searchParams = new URLSearchParams();
    rerender(<RagPipelinePage />);
    await act(async () =>
      pending.resolve({
        pipeline_run_id: "run-old",
        pipeline_type: "chat.answer",
        status: "completed",
      }),
    );

    expect(mockedGraph).not.toHaveBeenCalled();
  });
});
