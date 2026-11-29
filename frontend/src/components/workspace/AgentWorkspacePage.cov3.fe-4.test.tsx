import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentWorkspacePage } from "@/components/workspace/AgentWorkspacePage";
import type { AgentRunDetailResponse, AgentRunListItem } from "@/lib/api/agent";

const mockApi = vi.hoisted(() => ({
  listAgentRuns: vi.fn(),
  getAgentRun: vi.fn(),
  createAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
  decideAgentRunApproval: vi.fn(),
  listAgentApprovals: vi.fn(),
  commentAgentRunApproval: vi.fn(),
  previewWorkflowPlan: vi.fn(),
  listCollections: vi.fn(),
  listAvailableConnectorConnections: vi.fn(),
  listDocuments: vi.fn(),
}));

vi.mock("@/lib/api/agent", () => ({
  listAgentRuns: (...args: unknown[]) => mockApi.listAgentRuns(...args),
  getAgentRun: (...args: unknown[]) => mockApi.getAgentRun(...args),
  createAgentRun: (...args: unknown[]) => mockApi.createAgentRun(...args),
  cancelAgentRun: (...args: unknown[]) => mockApi.cancelAgentRun(...args),
  decideAgentRunApproval: (...args: unknown[]) =>
    mockApi.decideAgentRunApproval(...args),
  listAgentApprovals: (...args: unknown[]) =>
    mockApi.listAgentApprovals(...args),
  commentAgentRunApproval: (...args: unknown[]) =>
    mockApi.commentAgentRunApproval(...args),
}));

vi.mock("@/lib/api/workflow-planner", () => ({
  previewWorkflowPlan: (...args: unknown[]) =>
    mockApi.previewWorkflowPlan(...args),
}));

vi.mock("@/lib/api/collections", () => ({
  listCollections: (...args: unknown[]) => mockApi.listCollections(...args),
}));

vi.mock("@/lib/api/connectors", () => ({
  listAvailableConnectorConnections: (...args: unknown[]) =>
    mockApi.listAvailableConnectorConnections(...args),
}));

vi.mock("@/lib/api/documents", () => ({
  listDocuments: (...args: unknown[]) => mockApi.listDocuments(...args),
}));

const NOW = "2026-06-16T10:00:00.000Z";

type Step = AgentRunDetailResponse["steps"][number];
type ToolCall = AgentRunDetailResponse["tool_calls"][number];

function makeListItem(
  overrides: Partial<AgentRunListItem> = {},
): AgentRunListItem {
  return {
    run_id: "run-1",
    status: "completed",
    objective: "Review the contracts",
    total_cost_usd: "0.0014",
    trace_request_id: null,
    error_message: null,
    started_at: NOW,
    completed_at: NOW,
    cancelled_at: null,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function makeDetail(
  overrides: Partial<AgentRunDetailResponse> = {},
): AgentRunDetailResponse {
  return {
    run_id: "run-1",
    organization_id: "org-1",
    user_id: "user-1",
    status: "completed",
    surface: "api",
    objective: "Review the contracts",
    total_cost_usd: "0.0014",
    trace_request_id: null,
    error_message: null,
    outcome: {},
    started_at: NOW,
    completed_at: NOW,
    cancelled_at: null,
    created_at: NOW,
    updated_at: NOW,
    steps: [],
    tool_calls: [],
    approvals: [],
    ...overrides,
  };
}

function makeStep(overrides: Partial<Step> = {}): Step {
  return {
    step_id: "step-1",
    sequence: 1,
    step_name: "search_documents",
    status: "completed",
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function makeToolCall(overrides: Partial<ToolCall> = {}): ToolCall {
  return {
    tool_call_id: "tc-1",
    call_id: "call-1",
    tool_name: "fetch_document",
    surface: "api",
    effect_policy: "read_only",
    status: "completed",
    attempt_number: 1,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AgentWorkspacePage />
    </QueryClientProvider>,
  );
}

function setRun(
  detail: Partial<AgentRunDetailResponse> = {},
  listItem: Partial<AgentRunListItem> = {},
) {
  mockApi.listAgentRuns.mockResolvedValue({
    runs: [makeListItem(listItem)],
    total: 1,
    limit: 20,
    offset: 0,
  });
  mockApi.getAgentRun.mockResolvedValue(makeDetail(detail));
}

beforeEach(() => {
  vi.resetAllMocks();
  mockApi.listAgentApprovals.mockResolvedValue({
    approvals: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  mockApi.listDocuments.mockResolvedValue({ items: [], total: 0 });
  mockApi.listCollections.mockResolvedValue({ items: [], total: 0 });
  mockApi.listAvailableConnectorConnections.mockResolvedValue({
    items: [],
    total: 0,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AgentWorkspacePage step timeline", () => {
  it("formats step durations and shows step errors", async () => {
    setRun({
      steps: [
        makeStep({ step_id: "a", step_name: "fast_step", duration_ms: 999 }),
        makeStep({
          step_id: "b",
          step_name: "slow_step",
          status: "failed",
          duration_ms: 1500,
          error_message: "Tool timed out",
        }),
        makeStep({
          step_id: "c",
          step_name: "long_step",
          status: "running",
          duration_ms: 125_000,
        }),
        makeStep({ step_id: "d", step_name: "queued_step", status: "queued" }),
      ],
    });
    renderPage();

    expect(await screen.findByText("999ms")).toBeInTheDocument();
    expect(screen.getByText("1.5s")).toBeInTheDocument();
    expect(screen.getByText("2m 5s")).toBeInTheDocument();
    expect(screen.getByText("Tool timed out")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /fast_step/ })).toHaveTextContent(
      "check_circle",
    );
    expect(screen.getByRole("button", { name: /slow_step/ })).toHaveTextContent(
      "error",
    );
    expect(screen.getByRole("button", { name: /long_step/ })).toHaveTextContent(
      "progress_activity",
    );
    expect(
      screen.getByRole("button", { name: /queued_step/ }),
    ).toHaveTextContent("radio_button_unchecked");
  });

  it("expands a step to show stringified inputs and outputs", async () => {
    const user = userEvent.setup();
    setRun({
      steps: [
        makeStep({
          step_id: "a",
          step_name: "both_step",
          inputs: { filter: { year: 2026 }, skipped: null },
          outputs: { total: 3 },
        }),
        makeStep({
          step_id: "b",
          step_name: "input_only_step",
          inputs: { query: "alpha" },
          outputs: {},
        }),
        makeStep({
          step_id: "c",
          step_name: "output_only_step",
          outputs: { hits: 7 },
        }),
        makeStep({ step_id: "d", step_name: "bare_step" }),
      ],
    });
    renderPage();

    const both = await screen.findByRole("button", { name: /both_step/ });
    await user.click(both);
    expect(both).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Inputs")).toBeInTheDocument();
    expect(screen.getByText("Outputs")).toBeInTheDocument();
    expect(screen.getByText('{"year":2026}')).toBeInTheDocument();
    expect(screen.getByText("total:")).toBeInTheDocument();
    expect(screen.queryByText("skipped:")).not.toBeInTheDocument();

    await user.click(both);
    expect(both).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Inputs")).not.toBeInTheDocument();

    const inputOnly = screen.getByRole("button", { name: /input_only_step/ });
    await user.click(inputOnly);
    expect(screen.getByText("alpha")).toBeInTheDocument();
    expect(screen.queryByText("Outputs")).not.toBeInTheDocument();
    await user.click(inputOnly);

    const outputOnly = screen.getByRole("button", { name: /output_only_step/ });
    await user.click(outputOnly);
    expect(screen.getByText("hits:")).toBeInTheDocument();
    expect(screen.queryByText("Inputs")).not.toBeInTheDocument();
    await user.click(outputOnly);

    const bare = screen.getByRole("button", { name: /bare_step/ });
    await user.click(bare);
    expect(bare).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByText("Inputs")).not.toBeInTheDocument();
    expect(screen.queryByText("Outputs")).not.toBeInTheDocument();
  });
});

describe("AgentWorkspacePage tool call log", () => {
  it("expands tool calls with sizes, outputs and errors", async () => {
    const user = userEvent.setup();
    setRun({
      tool_calls: [
        makeToolCall({
          input_size_bytes: 40,
          output_size_bytes: 60,
          latency_ms: 180,
          output: { total: 3 },
          error: { code: "timeout" },
        }),
        makeToolCall({
          tool_call_id: "tc-2",
          tool_name: "bare_tool",
          input_size_bytes: null,
          output_size_bytes: null,
          latency_ms: null,
        }),
      ],
    });
    renderPage();

    await user.click(
      await screen.findByRole("button", { name: /Tool Call Log/ }),
    );
    const full = screen.getByRole("button", { name: /fetch_document/ });
    expect(full).toHaveTextContent("180ms");
    await user.click(full);

    expect(full).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("40B")).toBeInTheDocument();
    expect(screen.getByText("60B")).toBeInTheDocument();
    expect(screen.getByText("read_only")).toBeInTheDocument();
    expect(screen.getByText("total:")).toBeInTheDocument();
    expect(screen.getByText("code:")).toBeInTheDocument();
    expect(screen.getByText("timeout")).toBeInTheDocument();
    await user.click(full);
    expect(screen.queryByText("40B")).not.toBeInTheDocument();

    const bare = screen.getByRole("button", { name: /bare_tool/ });
    expect(bare).not.toHaveTextContent("ms");
    await user.click(bare);
    expect(screen.getByText("read_only")).toBeInTheDocument();
    expect(screen.queryByText(/\dB$/)).not.toBeInTheDocument();
    expect(screen.queryByText("Outputs")).not.toBeInTheDocument();
    expect(screen.queryByText("Error")).not.toBeInTheDocument();
  });

  it("shows the empty tool log and switches back to the timeline", async () => {
    const user = userEvent.setup();
    setRun();
    renderPage();

    await user.click(
      await screen.findByRole("button", { name: /Tool Call Log/ }),
    );
    expect(screen.getByText("No tool calls")).toBeInTheDocument();
    expect(screen.queryByText("Final answer")).not.toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Reasoning Timeline" }),
    );
    expect(screen.getByText("Final answer")).toBeInTheDocument();
    expect(screen.queryByText("No tool calls")).not.toBeInTheDocument();
  });
});
