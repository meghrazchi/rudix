import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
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
const PRESET_OBJECTIVE =
  "Build an audit evidence pack from the selected sources with citations.";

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
  return screen.getByPlaceholderText(
    "Describe what the workflow should accomplish…",
  );
}

function scopeTrigger() {
  return screen.getByRole("button", { name: /Select scope/ });
}

function previewButton() {
  return screen.getByRole("button", { name: "Preview plan" });
}

async function previewRequest(user: UserEvent): Promise<AgentRuntimeRequest> {
  const before = mockApi.previewWorkflowPlan.mock.calls.length;
  await user.click(previewButton());
  await screen.findByText("Plan preview");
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
  delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
});

describe("AgentWorkspacePage source scope", () => {
  it("adds and removes selected documents", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(objectiveBox(), "Summarise docs");

    await user.click(scopeTrigger());
    await user.click(screen.getByRole("button", { name: "Files" }));
    const doc = await screen.findByRole("button", { name: /policy\.pdf/ });
    await user.click(doc);
    expect(doc).toHaveTextContent("Selected");
    await user.click(doc);
    expect(doc).not.toHaveTextContent("Selected");
    await user.click(doc);
    await user.click(screen.getByRole("button", { name: "Apply" }));

    expect(scopeTrigger()).toHaveTextContent("1 selected document");
    expect((await previewRequest(user)).document_ids).toEqual(["doc-1"]);

    await user.click(scopeTrigger());
    await user.click(screen.getByRole("button", { name: /policy\.pdf/ }));
    // toggling a source discards the stale preview
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(scopeTrigger()).toHaveTextContent("All accessible documents");
    expect((await previewRequest(user)).document_ids).toBeUndefined();
  });

  it("sends selected collections and drops the scope once emptied", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(objectiveBox(), "Summarise collections");

    await user.click(scopeTrigger());
    const collectionTab = screen.getByRole("button", { name: "Collection" });
    await waitFor(() => expect(collectionTab).toBeEnabled());
    await user.click(collectionTab);
    const finance = screen.getByRole("checkbox", { name: /Finance/ });
    await user.click(finance);
    expect(finance).toBeChecked();
    await user.click(finance);
    expect(finance).not.toBeChecked();
    await user.click(finance);
    await user.click(screen.getByRole("button", { name: "Apply" }));

    expect(scopeTrigger()).toHaveTextContent("1 selected collection");
    expect((await previewRequest(user)).source_scope).toEqual({
      mode: "collections",
      collection_ids: ["collection-1"],
    });

    await user.click(scopeTrigger());
    await user.click(screen.getByRole("checkbox", { name: /Finance/ }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(scopeTrigger()).toHaveTextContent("Collections");
    expect((await previewRequest(user)).source_scope).toBeUndefined();
  });

  it("combines connector connections and provider sources", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(objectiveBox(), "Summarise connectors");

    await user.click(scopeTrigger());
    const connectorTab = screen.getByRole("button", { name: "Connectors" });
    await waitFor(() => expect(connectorTab).toBeEnabled());
    await user.click(connectorTab);
    const connection = screen.getByRole("checkbox", {
      name: /Confluence workspace/,
    });
    const root = screen.getByRole("button", { name: "ENG" });
    await user.click(connection);
    await user.click(connection);
    expect(connection).not.toBeChecked();
    await user.click(connection);
    await user.click(root);
    await user.click(root);
    await user.click(root);
    await user.click(screen.getByRole("button", { name: "Apply" }));

    expect(scopeTrigger()).toHaveTextContent("2 selected connectors");
    expect((await previewRequest(user)).source_scope).toEqual({
      mode: "connector_sources",
      connection_ids: ["connector-1"],
      provider_source_ids: ["ENG"],
    });

    // provider source alone still scopes the run
    await user.click(scopeTrigger());
    await user.click(
      screen.getByRole("checkbox", { name: /Confluence workspace/ }),
    );
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(scopeTrigger()).toHaveTextContent("1 selected connector");
    expect((await previewRequest(user)).source_scope).toEqual({
      mode: "connector_sources",
      connection_ids: [],
      provider_source_ids: ["ENG"],
    });

    await user.click(scopeTrigger());
    // re-selects the connection and removes the provider source
    await user.click(screen.getByRole("button", { name: "ENG" }));
    await user.click(
      screen.getByRole("checkbox", { name: /Confluence workspace/ }),
    );
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(scopeTrigger()).toHaveTextContent("Connectors");
    expect((await previewRequest(user)).source_scope).toBeUndefined();
  });

  it("sends no sources when RAG is switched off", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(objectiveBox(), "Answer directly");

    await user.click(scopeTrigger());
    await user.click(screen.getByRole("button", { name: /No RAG/ }));
    await user.click(screen.getByRole("button", { name: "Apply" }));

    expect(scopeTrigger()).toHaveTextContent("No RAG");
    const request = await previewRequest(user);
    expect(request.source_scope).toBeUndefined();
    expect(request.document_ids).toBeUndefined();
  });
});

describe("AgentWorkspacePage budget and mode controls", () => {
  it("applies slider and mode changes and discards stale previews", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(objectiveBox(), "Check budget");
    const [steps, toolCalls, cost] = screen.getAllByRole("slider");

    await previewRequest(user);
    fireEvent.change(steps, { target: { value: "3" } });
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();

    await previewRequest(user);
    fireEvent.change(toolCalls, { target: { value: "7" } });
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();

    await previewRequest(user);
    fireEvent.change(cost, { target: { value: "5" } });
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();
    expect(screen.getByText("$5.00")).toBeInTheDocument();

    await previewRequest(user);
    await user.click(screen.getByRole("button", { name: "Answer" }));
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();

    const request = await previewRequest(user);
    expect(request.mode).toBe("answer");
    expect(request.budget).toEqual({
      max_steps: 3,
      max_tool_calls: 7,
      max_total_cost_usd: 5,
    });
  });

  it("caps the estimate by the cost limit and treats blank text as default size", () => {
    renderPage();
    const [steps, , cost] = screen.getAllByRole("slider");

    fireEvent.change(objectiveBox(), { target: { value: "   " } });
    fireEvent.change(cost, { target: { value: "0.5" } });
    expect(
      screen.getByText(
        "Likely about 4 steps and up to $0.50 based on current caps.",
      ),
    ).toBeInTheDocument();

    fireEvent.change(steps, { target: { value: "2" } });
    expect(
      screen.getByText(
        "Likely about 2 steps and up to $0.40 based on current caps.",
      ),
    ).toBeInTheDocument();
    expect(previewButton()).toBeDisabled();
  });
});

describe("AgentWorkspacePage plan preview and execution", () => {
  it("shows the approval warning and falls back to the preset label", async () => {
    const user = userEvent.setup();
    mockApi.previewWorkflowPlan.mockImplementation(
      async (payload: PreviewPayload) =>
        makePreview(payload.request, {
          workflow_type: null,
          requires_approval: true,
          plan: [{ step_name: "publish_report", tool_name: "export_report" }],
        }),
    );
    renderPage();
    await user.type(objectiveBox(), "Export the report");
    await previewRequest(user);

    expect(
      screen.getByText("This plan includes approval-gated actions."),
    ).toBeInTheDocument();
    expect(screen.getByText("publish_report")).toBeInTheDocument();
    expect(screen.getByText("strategy comparison")).toBeInTheDocument();
    // preset picker plus preview title
    expect(screen.getAllByText("Audit evidence pack")).toHaveLength(2);
  });

  it("uses the preset objective when the text was cleared while previewing", async () => {
    const user = userEvent.setup();
    let resolvePreview: (value: WorkflowPlanPreviewResponse) => void = () => {};
    mockApi.previewWorkflowPlan.mockImplementationOnce(
      () =>
        new Promise<WorkflowPlanPreviewResponse>((resolve) => {
          resolvePreview = resolve;
        }),
    );
    renderPage();
    await user.type(objectiveBox(), "First objective");
    await user.click(previewButton());
    expect(
      await screen.findByRole("button", { name: "Building plan…" }),
    ).toBeDisabled();

    await user.clear(objectiveBox());
    await act(async () => {
      resolvePreview(makePreview({ objective: "First objective" }));
    });
    await waitFor(() => expect(previewButton()).toBeEnabled());
    await user.click(previewButton());

    await waitFor(() =>
      expect(mockApi.previewWorkflowPlan).toHaveBeenCalledTimes(2),
    );
    const [payload] = mockApi.previewWorkflowPlan.mock.calls[1] as [
      PreviewPayload,
    ];
    expect(payload.request.objective).toBe(PRESET_OBJECTIVE);
    expect(payload.request.question).toBe(PRESET_OBJECTIVE);
    expect(payload.request.document_query).toBe(PRESET_OBJECTIVE);
  });

  it("shows a pending label while the run is starting", async () => {
    const user = userEvent.setup();
    mockApi.createAgentRun.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.type(objectiveBox(), "Start the run");
    await previewRequest(user);
    await user.click(screen.getByRole("button", { name: "Execute workflow" }));

    expect(
      await screen.findByRole("button", { name: "Starting run…" }),
    ).toBeDisabled();
  });

  it("reports an execution error and clears it on the next edit", async () => {
    const user = userEvent.setup();
    mockApi.createAgentRun.mockRejectedValue(new Error("Quota exceeded"));
    renderPage();
    await user.type(objectiveBox(), "Start the run");
    await previewRequest(user);
    await user.click(screen.getByRole("button", { name: "Execute workflow" }));

    expect(await screen.findByText("Quota exceeded")).toBeInTheDocument();
    await user.type(objectiveBox(), " again");
    expect(screen.queryByText("Quota exceeded")).not.toBeInTheDocument();
  });

  it("selects the new run, resets the form and scrolls to the detail", async () => {
    const user = userEvent.setup();
    const scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollIntoView;
    mockApi.createAgentRun.mockResolvedValue({
      run: { run_id: "run-new", status: "queued" },
    });
    mockApi.getAgentRun.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.type(objectiveBox(), "Start the run");
    await previewRequest(user);
    await user.click(screen.getByRole("button", { name: "Execute workflow" }));

    await waitFor(() =>
      expect(scrollIntoView).toHaveBeenCalledWith({
        behavior: "smooth",
        block: "start",
      }),
    );
    expect(mockApi.getAgentRun).toHaveBeenCalledWith("run-new");
    expect(objectiveBox()).toHaveValue("");
    expect(screen.queryByText("Plan preview")).not.toBeInTheDocument();
  });
});
