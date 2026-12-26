import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentWorkspacePage } from "@/components/workspace/AgentWorkspacePage";
import type { AgentRuntimeRequest } from "@/lib/api/agent";
import type { WorkflowPlanPreviewResponse } from "@/lib/api/workflow-planner";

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

type PreviewPayload = { request: AgentRuntimeRequest };

function makePreview(
  request: AgentRuntimeRequest,
  overrides: Partial<WorkflowPlanPreviewResponse> = {},
): WorkflowPlanPreviewResponse {
  return {
    objective: "Planned objective",
    mode: "compare",
    plan: [
      {
        step_name: "discover_documents",
        tool_name: "search_documents",
        rationale: "Find indexed documents.",
      },
    ],
    workflow_type: "audit_evidence_pack",
    planner_strategy: "comparison",
    planner_high_risk: false,
    requires_approval: false,
    requested_actions: [],
    request,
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

function objectiveBox() {
  return screen.getByPlaceholderText("Describe the result you need…");
}

function previewButton() {
  return screen.getByRole("button", { name: "Show the plan" });
}

async function previewRequest(user: UserEvent): Promise<AgentRuntimeRequest> {
  const before = mockApi.previewWorkflowPlan.mock.calls.length;
  await user.click(previewButton());
  await screen.findByRole("heading", { name: "Plan" });
  expect(mockApi.previewWorkflowPlan).toHaveBeenCalledTimes(before + 1);
  const [payload] = mockApi.previewWorkflowPlan.mock.calls[before] as [
    PreviewPayload,
  ];
  return payload.request;
}

beforeEach(() => {
  vi.resetAllMocks();
  mockApi.listAgentRuns.mockResolvedValue({
    runs: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  mockApi.listAgentApprovals.mockResolvedValue({
    approvals: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  mockApi.listDocuments.mockResolvedValue({
    items: [
      {
        document_id: "doc-1",
        filename: "policy.pdf",
        file_type: "pdf",
        status: "indexed",
        chunk_count: 6,
        created_at: NOW,
        updated_at: NOW,
      },
    ],
    total: 1,
  });
  mockApi.listCollections.mockResolvedValue({
    items: [{ collection_id: "collection-1", name: "Finance" }],
    total: 1,
  });
  mockApi.listAvailableConnectorConnections.mockResolvedValue({
    items: [
      {
        id: "connector-1",
        provider_key: "confluence",
        display_name: "Confluence workspace",
        auth_config: { space_keys: ["ENG"] },
      },
    ],
    total: 1,
  });
  mockApi.previewWorkflowPlan.mockImplementation(
    async (payload: PreviewPayload) => makePreview(payload.request),
  );
});

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("AgentWorkspacePage run started while offline", () => {
  it("builds the request from the form when the plan was discarded", async () => {
    const user = userEvent.setup();
    mockApi.createAgentRun.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByRole("heading", { name: "New task" });
    await user.type(objectiveBox(), "Start the run");
    await previewRequest(user);

    act(() => onlineManager.setOnline(false));
    await user.click(screen.getByRole("button", { name: "Start the task" }));
    expect(mockApi.createAgentRun).not.toHaveBeenCalled();
    // Editing drops the previewed plan while the mutation is still paused.
    await user.type(objectiveBox(), " again");
    await act(async () => {
      onlineManager.setOnline(true);
    });

    await waitFor(() =>
      expect(mockApi.createAgentRun).toHaveBeenCalledWith({
        agentic_mode: true,
        request: expect.objectContaining({
          objective: "Start the run again",
          question: "Start the run again",
        }),
      }),
    );
  });
});
