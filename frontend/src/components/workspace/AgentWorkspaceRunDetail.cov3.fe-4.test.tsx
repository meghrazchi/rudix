import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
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
  findWorkflowDocuments: vi.fn(),
  listCollections: vi.fn(),
  listAvailableConnectorConnections: vi.fn(),
  listDocuments: vi.fn(),
}));

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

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
  findWorkflowDocuments: (...args: unknown[]) =>
    mockApi.findWorkflowDocuments(...args),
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

type Approval = AgentRunDetailResponse["approvals"][number];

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

function makeApproval(overrides: Partial<Approval> = {}): Approval {
  return {
    approval_id: "appr-1",
    agent_run_id: "run-1",
    status: "pending",
    request_summary: "Confirm tool use",
    decision_reason: null,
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

describe("AgentWorkspacePage run detail fallbacks", () => {
  it("falls back to document id and source number for citation titles", async () => {
    setRun({
      outcome: {
        answer: "Grounded answer.",
        citations: [{ document_id: "doc-9" }, { snippet: 5 }],
        confidence: "high",
      },
    });
    renderPage();

    expect(await screen.findByText("Grounded answer.")).toBeInTheDocument();
    expect(screen.getByText("Citations (2)")).toBeInTheDocument();
    expect(screen.getByText("doc-9")).toBeInTheDocument();
    expect(screen.getByText("Source 2")).toBeInTheDocument();
    expect(screen.queryByText("5")).not.toBeInTheDocument();
  });

  it("renders placeholders for a run without outcome, cost, objective or start", async () => {
    setRun(
      {
        objective: null,
        outcome: undefined,
        total_cost_usd: null,
        started_at: null,
      },
      { objective: null, error_message: "Budget exhausted" },
    );
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Untitled task" }),
    ).toBeInTheDocument();
    // one in the list item, one in the detail heading
    expect(screen.getAllByText("Untitled task")).toHaveLength(2);
    expect(screen.getByText("Budget exhausted")).toBeInTheDocument();
    expect(screen.queryByText(/^Started/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Citations/)).not.toBeInTheDocument();
  });

  it("shows a timestamp that is not a date as it is", async () => {
    setRun({ started_at: "soon" }, { created_at: "today" });
    renderPage();

    expect(await screen.findByText("soon")).toBeInTheDocument();
    expect(screen.getByText("today")).toBeInTheDocument();
  });

  it("renders nothing in the detail pane when the run payload is empty", async () => {
    setRun();
    mockApi.getAgentRun.mockResolvedValue(null);
    renderPage();

    await waitFor(() =>
      expect(mockApi.getAgentRun).toHaveBeenCalledWith("run-1"),
    );
    await waitFor(() =>
      expect(screen.queryByText("Loading run…")).not.toBeInTheDocument(),
    );
    expect(
      screen.queryByRole("link", { name: /Full record/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("retries a failed run detail request", async () => {
    const user = userEvent.setup();
    setRun();
    mockApi.getAgentRun
      .mockRejectedValueOnce(new Error("Detail unavailable"))
      .mockResolvedValue(makeDetail());
    renderPage();

    expect(await screen.findByText("Detail unavailable")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByRole("link", { name: /Full record/ }),
    ).toHaveAttribute("href", "/workspace/agent/run-1/trace");
    expect(mockApi.getAgentRun).toHaveBeenCalledTimes(2);
  });

  it("retries a failed run list request", async () => {
    const user = userEvent.setup();
    mockApi.listAgentRuns
      .mockRejectedValueOnce(new Error("List unavailable"))
      .mockResolvedValue({ runs: [], total: 0, limit: 20, offset: 0 });
    renderPage();

    expect(await screen.findByText("List unavailable")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("What should be done?")).toBeInTheDocument();
    expect(mockApi.listAgentRuns).toHaveBeenCalledTimes(2);
  });

  it("disables cancel and relabels it while the request is in flight", async () => {
    const user = userEvent.setup();
    setRun({ status: "running" }, { status: "running" });
    mockApi.cancelAgentRun.mockReturnValue(new Promise(() => {}));
    renderPage();

    await user.click(
      await screen.findByRole("button", { name: "Cancel task" }),
    );

    expect(
      await screen.findByRole("button", { name: "Cancelling…" }),
    ).toBeDisabled();
  });
});

describe("AgentWorkspacePage approvals", () => {
  it("rejects with the typed reason and surfaces the decision error", async () => {
    const user = userEvent.setup();
    setRun(
      { status: "running", approvals: [makeApproval()] },
      { status: "running" },
    );
    mockApi.decideAgentRunApproval.mockRejectedValue(
      new Error("Approval already decided"),
    );
    renderPage();

    await user.type(
      await screen.findByPlaceholderText("Optional reason…"),
      "  too risky  ",
    );
    await user.click(screen.getByRole("button", { name: "Reject" }));

    expect(
      await screen.findByText("Approval already decided"),
    ).toBeInTheDocument();
    expect(mockApi.decideAgentRunApproval).toHaveBeenCalledWith(
      "run-1",
      "appr-1",
      { status: "rejected", reason: "too risky" },
    );
  });

  it("refetches the run after a successful approval with no reason", async () => {
    const user = userEvent.setup();
    setRun(
      { status: "running", approvals: [makeApproval()] },
      { status: "running" },
    );
    mockApi.decideAgentRunApproval.mockResolvedValue(
      makeApproval({ status: "approved" }),
    );
    renderPage();

    const approve = await screen.findByRole("button", { name: "Approve" });
    mockApi.getAgentRun.mockResolvedValue(
      makeDetail({
        status: "running",
        approvals: [
          makeApproval({ status: "approved", decision_reason: "Looks safe" }),
        ],
      }),
    );
    await user.click(approve);

    expect(await screen.findByText("Approval history")).toBeInTheDocument();
    expect(screen.getByText("Reason: Looks safe")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Approve" }),
    ).not.toBeInTheDocument();
    expect(mockApi.decideAgentRunApproval).toHaveBeenCalledWith(
      "run-1",
      "appr-1",
      { status: "approved", reason: null },
    );
  });

  it("asks for a decision without a summary, and shows a bare answer", async () => {
    setRun(
      {
        status: "running",
        outcome: { answer: "Early answer." },
        approvals: [makeApproval({ request_summary: null })],
      },
      { status: "running" },
    );
    renderPage();

    expect(
      await screen.findByRole("button", { name: "Approve" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Confirm tool use")).not.toBeInTheDocument();
    expect(screen.getByText("Early answer.")).toBeInTheDocument();
    expect(screen.queryByText(/^Citations/)).not.toBeInTheDocument();
  });

  it("lists decided approvals as read-only history", async () => {
    setRun({
      approvals: [
        makeApproval({
          approval_id: "appr-2",
          status: "rejected",
          request_summary: null,
          decision_reason: null,
        }),
      ],
    });
    renderPage();

    expect(await screen.findByText("Approval history")).toBeInTheDocument();
    expect(screen.getByText("Rejected")).toBeInTheDocument();
    expect(screen.queryByText(/waiting for approval/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Reason:/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reject" }),
    ).not.toBeInTheDocument();
  });
});
