import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TaskDetail } from "@/components/workspace/tasks/TaskDetail";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

const mocks = vi.hoisted(() => ({
  getAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
  retryAgentRun: vi.fn(),
  copyToClipboard: vi.fn(),
  downloadMarkdown: vi.fn(),
}));

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);
vi.mock("@/lib/api/agent", () => ({
  getAgentRun: mocks.getAgentRun,
  cancelAgentRun: mocks.cancelAgentRun,
  retryAgentRun: mocks.retryAgentRun,
}));
vi.mock("@/lib/export-utils", async (original) => ({
  ...(await original<typeof import("@/lib/export-utils")>()),
  copyToClipboard: mocks.copyToClipboard,
  downloadMarkdown: mocks.downloadMarkdown,
}));
vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: ({
    citations,
    initialIndex,
    onClose,
  }: {
    citations: { chunk_id: string }[];
    initialIndex: number;
    onClose: () => void;
  }) => (
    <div role="dialog">
      {citations[initialIndex].chunk_id}
      <button onClick={onClose}>close</button>
    </div>
  ),
}));

const NOW = "2027-01-02T10:00:00.000Z";

function steps(...items: [string, string][]) {
  return items.map(([step_name, status], sequence) => ({
    step_id: `s-${sequence}`,
    sequence,
    step_name,
    status,
    created_at: NOW,
    updated_at: NOW,
  })) as unknown as AgentRunDetailResponse["steps"];
}

function setRun(overrides: Record<string, unknown>) {
  mocks.getAgentRun.mockResolvedValue({
    run_id: "run-1",
    organization_id: "org-1",
    status: "completed",
    surface: "api",
    objective: "Compare the policies",
    workflow_type: "policy_comparison",
    can_retry: false,
    steps: [],
    tool_calls: [],
    approvals: [],
    outcome: {},
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  });
}

const BODY = "- Two days a week.\n- Three days a week.";
const SECTIONS = [
  {
    key: "differences",
    title: "Differences",
    body: BODY,
    not_found: false,
    sources: [1, 2],
    sentence_sources: [
      { start: 2, end: 18, citation_numbers: [1] },
      { start: 21, end: 39, citation_numbers: [1, 2] },
    ],
    confidence: { category: "low" },
  },
  { key: "similarities", title: "In common", body: "", not_found: true },
  {
    key: "conflicts",
    title: "Contradictions",
    body: "",
    not_found: true,
    reason: "no_source",
  },
  {
    key: "from_a_newer_server",
    title: "Something new",
    body: "Plain text.",
    not_found: false,
    sentence_sources: null,
  },
];
const CITATIONS = [
  {
    document_id: "d-1",
    chunk_id: "c-1",
    filename: "old.pdf",
    page_number: 4,
    text_snippet: "two days",
  },
  { document_id: "d-2", chunk_id: "c-2", source_title: "New policy" },
  { document_id: "d-3", chunk_id: "c-3" },
];

function setReport(
  report: Record<string, unknown> = {},
  outcome: Record<string, unknown> = {},
  run: Record<string, unknown> = {},
) {
  setRun({
    outcome: {
      answer: "<redacted:answer>",
      citations: CITATIONS,
      report: {
        workflow_type: "policy_comparison",
        sections: SECTIONS,
        documents: [
          { document_id: "d-1", filename: "old.pdf", passages: 3 },
          { document_id: "d-2", filename: "new.pdf", passages: 2 },
        ],
        left_out: 1,
        removed: 2,
        ...report,
      },
      ...outcome,
    },
    ...run,
  });
}

function renderTask() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <TaskDetail runId="run-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("progress of a workflow run", () => {
  it("shows what is done, what runs, and what comes next", async () => {
    setRun({
      status: "running",
      steps: steps(
        ["plan", "completed"],
        ["read_documents", "completed"],
        ["draft_sections", "running"],
      ),
    });
    renderTask();
    const list = await screen.findByRole("list", { name: "Progress" });
    expect(
      within(list)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([
      "Read documents, done",
      "Write the report, in progress",
      "Check the sources, not started",
      "Put the report together, not started",
    ]);
    expect(
      screen.queryByRole("button", { name: "Try again" }),
    ).not.toBeInTheDocument();
  });

  it("goes on at the failed step when tried again", async () => {
    const user = userEvent.setup();
    setRun({
      status: "failed",
      can_retry: true,
      error_message: "The service is not available.",
      steps: steps(
        ["discover_documents", "completed"],
        ["read_documents", "failed"],
      ),
    });
    mocks.retryAgentRun.mockResolvedValue({ run: { run_id: "run-1" } });
    renderTask();
    expect(
      await screen.findByText("Read documents", { exact: false }),
    ).toHaveTextContent("Read documents, failed");
    expect(screen.getByText(/Find documents/)).toBeInTheDocument();
    expect(screen.getByText(/Finished steps are kept/)).toBeInTheDocument();

    setRun({ status: "queued" });
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Try again" }),
      ).not.toBeInTheDocument(),
    );
    expect(mocks.retryAgentRun).toHaveBeenCalledWith("run-1");
  });

  it("says why trying again did not work", async () => {
    const user = userEvent.setup();
    setRun({ status: "failed", can_retry: true });
    mocks.retryAgentRun.mockRejectedValue(new Error("Start a new one."));
    renderTask();
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Start a new one.",
    );
  });
});

describe("report of a workflow run", () => {
  it("shows every section with sources that open", async () => {
    const user = userEvent.setup();
    setReport();
    renderTask();
    const report = await screen.findByRole("region", { name: "Report" });
    // Two in the text, one in the list; the text renderer loads on demand.
    await waitFor(() =>
      expect(
        within(report).getAllByRole("button", { name: /old\.pdf, page 4/ }),
      ).toHaveLength(3),
    );
    expect(
      screen.getByText("The documents say nothing about this."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The documents give no reliable source for this."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Low confidence. Please check the sources."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Something new" }),
    ).toBeInTheDocument();
    expect(screen.getByText("old.pdf, new.pdf")).toBeInTheDocument();
    expect(
      screen.getByText(/1 selected document was not read/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("2 statements without a source were left out."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/redacted/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("list", { name: "Progress" }),
    ).not.toBeInTheDocument();

    await user.click(
      report.querySelector<HTMLElement>('[data-citation-chip="2"]')!,
    );
    expect(screen.getByRole("dialog")).toHaveTextContent("c-2");
    await user.click(screen.getByRole("button", { name: "close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Source 3" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("c-3");
  });

  it("copies and downloads it with the same numbers", async () => {
    const user = userEvent.setup();
    setReport();
    mocks.copyToClipboard.mockResolvedValueOnce(undefined);
    renderTask();
    await user.click(await screen.findByRole("button", { name: "Copy" }));
    expect(await screen.findByText("Copied")).toBeInTheDocument();
    const markdown = `# Compare the policies

## Differences

- Two days a week. [1]
- Three days a week. [1][2]

## Something new

Plain text.

## Sources

1. old.pdf, page 4
2. New policy
3. Source 3
`;
    expect(mocks.copyToClipboard).toHaveBeenCalledWith(markdown);
    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(mocks.downloadMarkdown).toHaveBeenCalledWith(
      markdown,
      "Compare the policies.md",
    );

    mocks.copyToClipboard.mockRejectedValueOnce(new Error("denied"));
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(
      await screen.findByText("Copying did not work."),
    ).toBeInTheDocument();
  });

  it("offers no copy of a report without findings", async () => {
    setReport(
      { sections: [SECTIONS[1]], left_out: 0, removed: 0 },
      { citations: [] },
    );
    renderTask();
    expect(
      await screen.findByText("The documents say nothing about this."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Copy" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Sources")).not.toBeInTheDocument();
    expect(screen.queryByText(/was not read/)).not.toBeInTheDocument();
  });

  it("has a name without a task text, and works without sources", async () => {
    const user = userEvent.setup();
    setReport(
      { sections: [SECTIONS[3]] },
      { citations: undefined },
      { objective: null },
    );
    renderTask();
    await user.click(await screen.findByRole("button", { name: "Download" }));
    expect(mocks.downloadMarkdown).toHaveBeenCalledWith(
      "# Report\n\n## Something new\n\nPlain text.\n",
      "Report.md",
    );
  });
});

describe("answer of another run", () => {
  it("takes the text from the last step instead of the placeholder", async () => {
    setRun({
      workflow_type: null,
      outcome: { answer: "<redacted:answer>" },
      steps: [{ ...steps(["a", "completed"])[0], outputs: { response: "42" } }],
    });
    renderTask();
    expect(await screen.findByText("42")).toBeInTheDocument();
    expect(screen.queryByText(/redacted/)).not.toBeInTheDocument();
  });

  it("shows no answer when the text was not kept", async () => {
    setRun({ workflow_type: null, outcome: { answer: "<redacted:answer>" } });
    renderTask();
    expect(await screen.findByText("Compare the policies")).toBeInTheDocument();
    expect(screen.queryByText("Final answer")).not.toBeInTheDocument();
  });
});
