import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { NewTaskForm } from "@/components/workspace/tasks/NewTaskForm";
import type { AgentRuntimeRequest } from "@/lib/api/agent";

const mockApi = vi.hoisted(() => ({
  createAgentRun: vi.fn(),
  findWorkflowDocuments: vi.fn(),
  listCollections: vi.fn(),
  listAvailableConnectorConnections: vi.fn(),
  listDocuments: vi.fn(),
}));

vi.mock("@/lib/api/agent", () => ({
  createAgentRun: mockApi.createAgentRun,
}));
vi.mock("@/lib/api/workflow-planner", () => ({
  findWorkflowDocuments: mockApi.findWorkflowDocuments,
}));
vi.mock("@/lib/api/collections", () => ({
  listCollections: mockApi.listCollections,
}));
vi.mock("@/lib/api/connectors", () => ({
  listAvailableConnectorConnections: mockApi.listAvailableConnectorConnections,
}));
vi.mock("@/lib/api/documents", () => ({
  listDocuments: mockApi.listDocuments,
}));

const NOW = "2027-01-02T10:00:00.000Z";
const onCreated = vi.fn();

function indexed(id: string, filename: string) {
  return {
    document_id: id,
    filename,
    file_type: "pdf",
    status: "indexed",
    created_at: NOW,
    updated_at: NOW,
  };
}

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <NewTaskForm onCreated={onCreated} />
    </QueryClientProvider>,
  );
}

const box = () => screen.getByLabelText("What should be done?");
const scope = () => screen.getByRole("button", { name: /Select scope/ });
const button = (name: string) => screen.getByRole("button", { name });

async function chooseKind(user: UserEvent, name: string) {
  await user.selectOptions(screen.getByLabelText("Kind of task"), name);
}

/** Starts the task and returns what was sent. */
async function startedRequest(user: UserEvent): Promise<AgentRuntimeRequest> {
  const before = mockApi.createAgentRun.mock.calls.length;
  await user.click(button("Start the task"));
  await waitFor(() =>
    expect(mockApi.createAgentRun).toHaveBeenCalledTimes(before + 1),
  );
  const [payload] = mockApi.createAgentRun.mock.calls[before] as [
    { agentic_mode: boolean; request: AgentRuntimeRequest },
  ];
  expect(payload.agentic_mode).toBe(true);
  return payload.request;
}

beforeEach(() => {
  vi.resetAllMocks();
  mockApi.createAgentRun.mockResolvedValue({
    run: { run_id: "run-new", status: "queued" },
  });
  mockApi.findWorkflowDocuments.mockResolvedValue([
    { document_id: "d-1", filename: "policy-2024.pdf", suggested: true },
    { document_id: "d-2", filename: "policy-2025.pdf", suggested: true },
    { document_id: "d-3", filename: "lunch-menu.pdf", suggested: false },
  ]);
  mockApi.listDocuments.mockResolvedValue({
    items: [indexed("doc-1", "policy.pdf"), indexed("doc-2", "travel.pdf")],
    total: 2,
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
});

describe("offered documents", () => {
  it("searches first, then reads only the ticked documents", async () => {
    const user = userEvent.setup();
    renderForm();
    expect(button("Find documents")).toBeDisabled();
    await user.type(box(), " Compare the policies ");
    await user.click(button("Find documents"));

    expect(await screen.findByText("3 documents fit")).toBeInTheDocument();
    expect(mockApi.findWorkflowDocuments).toHaveBeenCalledWith(
      "Compare the policies",
    );
    expect(mockApi.createAgentRun).not.toHaveBeenCalled();
    expect(screen.getByLabelText("policy-2024.pdf")).toBeChecked();
    // A weak match is offered, never chosen in advance.
    expect(screen.getByLabelText("lunch-menu.pdf")).not.toBeChecked();

    await user.click(screen.getByLabelText("policy-2024.pdf"));
    expect(
      screen.getByText("Select at least 2 documents."),
    ).toBeInTheDocument();
    expect(button("Start the task")).toBeDisabled();
    await user.click(screen.getByLabelText("lunch-menu.pdf"));

    expect(await startedRequest(user)).toEqual({
      objective: "Compare the policies",
      question: "Compare the policies",
      workflow_type: "policy_comparison",
      document_ids: ["d-2", "d-3"],
      source_scope: undefined,
    });
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("run-new"));
  });

  it("keeps the text and the documents when the kind of task changes", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "Check the contracts");
    await user.click(button("Find documents"));
    await user.click(await screen.findByLabelText("policy-2024.pdf"));
    await chooseKind(user, "Contract analysis");

    // One document is enough for this kind.
    expect(await startedRequest(user)).toMatchObject({
      objective: "Check the contracts",
      workflow_type: "contract_obligation_analysis",
      document_ids: ["d-2"],
    });
  });

  it("searches again after the text was changed", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "First text");
    await user.click(button("Find documents"));
    await screen.findByText("3 documents fit");
    await user.type(box(), "!");
    expect(screen.queryByText("3 documents fit")).not.toBeInTheDocument();
    expect(button("Find documents")).toBeEnabled();
  });

  it("says when no document fits", async () => {
    const user = userEvent.setup();
    mockApi.findWorkflowDocuments.mockResolvedValue([]);
    renderForm();
    await user.type(box(), "Unicorn rules");
    await user.click(button("Find documents"));
    expect(
      await screen.findByText(/No documents fit this text/),
    ).toBeInTheDocument();
    expect(button("Find documents")).toBeEnabled();
  });

  it("shows why the search failed until the next edit", async () => {
    const user = userEvent.setup();
    mockApi.findWorkflowDocuments.mockRejectedValue(new Error("Rate limited"));
    renderForm();
    await user.type(box(), "Compare");
    await user.click(button("Find documents"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Rate limited");
    await user.type(box(), "!");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("chosen sources", () => {
  it("starts at once with chosen documents and asks for a second one", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "Compare docs");
    await user.click(scope());
    // A task always needs documents.
    expect(
      screen.queryByRole("button", { name: /Without documents/ }),
    ).not.toBeInTheDocument();
    await user.click(button("Files"));
    await user.click(
      await screen.findByRole("button", { name: /policy\.pdf/ }),
    );
    await user.click(button("Apply"));
    expect(scope()).toHaveTextContent("1 selected document");
    expect(button("Start the task")).toBeDisabled();

    await user.click(scope());
    await user.click(screen.getByRole("button", { name: /travel\.pdf/ }));
    await user.click(button("Apply"));
    expect((await startedRequest(user)).document_ids).toEqual([
      "doc-1",
      "doc-2",
    ]);
    expect(mockApi.findWorkflowDocuments).not.toHaveBeenCalled();
  });

  it("goes back to the search once the documents are deselected", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "Compare docs");
    await user.click(scope());
    await user.click(button("Files"));
    const doc = await screen.findByRole("button", { name: /policy\.pdf/ });
    await user.click(doc);
    await user.click(button("Apply"));
    expect(scope()).toHaveTextContent("1 selected document");
    await user.click(scope());
    await user.click(screen.getByRole("button", { name: /policy\.pdf/ }));
    await user.click(button("Cancel"));
    expect(scope()).toHaveTextContent("All accessible documents");
    expect(button("Find documents")).toBeEnabled();
  });

  it("sends chosen collections, and none once they are deselected", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "Compare collections");
    await user.click(scope());
    await waitFor(() => expect(button("Collection")).toBeEnabled());
    await user.click(button("Collection"));
    await user.click(screen.getByRole("checkbox", { name: /Finance/ }));
    await user.click(button("Apply"));
    expect(scope()).toHaveTextContent("1 selected collection");
    expect(await startedRequest(user)).toMatchObject({
      document_ids: [],
      source_scope: {
        mode: "collections",
        collection_ids: ["collection-1"],
      },
    });

    await user.click(scope());
    await user.click(screen.getByRole("checkbox", { name: /Finance/ }));
    await user.click(button("Cancel"));
    expect(scope()).toHaveTextContent("Collections");
    expect(button("Find documents")).toBeEnabled();
  });

  it("combines connections and their sources", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(box(), "Summarize connectors");
    await user.click(scope());
    await waitFor(() => expect(button("Connectors")).toBeEnabled());
    await user.click(button("Connectors"));
    await user.click(
      screen.getByRole("checkbox", { name: /Confluence workspace/ }),
    );
    await user.click(button("ENG"));
    await user.click(button("Apply"));
    expect(scope()).toHaveTextContent("2 selected connectors");
    expect((await startedRequest(user)).source_scope).toEqual({
      mode: "connector_sources",
      connection_ids: ["connector-1"],
      provider_source_ids: ["ENG"],
    });

    await user.click(scope());
    await user.click(button("ENG"));
    await user.click(
      screen.getByRole("checkbox", { name: /Confluence workspace/ }),
    );
    await user.click(button("Cancel"));
    expect(scope()).toHaveTextContent("Connectors");
  });
});

describe("starting", () => {
  it("fills in an example for the chosen kind", async () => {
    const user = userEvent.setup();
    renderForm();
    await chooseKind(user, "Summary");
    await user.click(button("Use an example text"));
    expect(box()).toHaveValue(
      "Summarize the decisions and open tasks of the last project meetings.",
    );
    expect(
      screen.queryByRole("button", { name: "Use an example text" }),
    ).not.toBeInTheDocument();
  });

  it("cannot be sent twice or without a text", async () => {
    const user = userEvent.setup();
    mockApi.findWorkflowDocuments.mockReturnValue(new Promise(() => {}));
    renderForm();
    fireEvent.change(box(), { target: { value: "  a  " } });
    expect(button("Find documents")).toBeDisabled();
    await user.type(box(), "bcd");
    await user.click(button("Find documents"));
    expect(
      await screen.findByRole("button", { name: "Finding documents…" }),
    ).toBeDisabled();
  });

  it("shows that it starts, and why starting failed", async () => {
    const user = userEvent.setup();
    let fail: (reason: Error) => void = () => {};
    mockApi.createAgentRun.mockReturnValue(
      new Promise((_, reject) => {
        fail = reject;
      }),
    );
    renderForm();
    await user.type(box(), "Compare");
    await user.click(button("Find documents"));
    await screen.findByText("3 documents fit");
    await user.click(button("Start the task"));
    expect(
      await screen.findByRole("button", { name: "Starting…" }),
    ).toBeDisabled();
    fail(new Error("Quota exceeded"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Quota exceeded",
    );
    expect(onCreated).not.toHaveBeenCalled();
  });
});
