import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentApprovalQueuePanel } from "@/components/workspace/AgentApprovalQueuePanel";
import type { AgentApprovalQueueItem } from "@/lib/api/agent";

const mockApi = vi.hoisted(() => ({
  listAgentApprovals: vi.fn(),
  decideAgentRunApproval: vi.fn(),
  commentAgentRunApproval: vi.fn(),
}));

vi.mock("@/lib/api/agent", () => ({
  listAgentApprovals: (...args: unknown[]) =>
    mockApi.listAgentApprovals(...args),
  decideAgentRunApproval: (...args: unknown[]) =>
    mockApi.decideAgentRunApproval(...args),
  commentAgentRunApproval: (...args: unknown[]) =>
    mockApi.commentAgentRunApproval(...args),
}));

const NOW = "2026-06-19T10:00:00.000Z";

function makeItem(
  overrides: Partial<AgentApprovalQueueItem> = {},
): AgentApprovalQueueItem {
  return {
    approval_id: "appr-1",
    agent_run_id: "run-1",
    status: "pending",
    risk_level: "low",
    tool_name: "file_write",
    request_summary: "Agent wants to write a file",
    expires_at: null,
    run_objective: null,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function response(approvals: AgentApprovalQueueItem[]) {
  return { approvals, total: approvals.length, limit: 20, offset: 0 };
}

function renderPanel() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AgentApprovalQueuePanel />
    </QueryClientProvider>,
  );
}

const inMs = (ms: number) => new Date(Date.now() + ms).toISOString();

describe("AgentApprovalQueuePanel expiry and risk", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("highlights only countdowns under two minutes", async () => {
    mockApi.listAgentApprovals.mockResolvedValue(
      response([
        makeItem({ approval_id: "appr-far", expires_at: inMs(600_000) }),
        makeItem({ approval_id: "appr-near", expires_at: inMs(90_000) }),
      ]),
    );
    renderPanel();

    const far = await screen.findByText(/^Expires in (9|10)m \d+s$/);
    const near = screen.getByText(/^Expires in 1m \d+s$/);
    expect(far).not.toHaveClass("text-app-danger");
    expect(near).toHaveClass("text-app-danger");
  });

  it("ticks the countdown until the approval expires", async () => {
    mockApi.listAgentApprovals.mockResolvedValue(
      response([makeItem({ expires_at: inMs(2_000) })]),
    );
    renderPanel();

    expect(
      await screen.findByText(/^Expires in 0m [0-2]s$/),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Expired", undefined, { timeout: 4_000 }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Expires in/)).not.toBeInTheDocument();
  });

  it("omits what is not known and shows an unknown risk as it is", async () => {
    mockApi.listAgentApprovals.mockResolvedValue(
      response([
        makeItem({
          risk_level: "SEVERE",
          tool_name: null,
          request_summary: null,
          expires_at: null,
        }),
      ]),
    );
    renderPanel();

    expect(await screen.findByText("SEVERE")).toBeInTheDocument();
    expect(screen.getByText("Approval required")).toBeInTheDocument();
    expect(screen.queryByText(/Expire/)).not.toBeInTheDocument();
    expect(screen.queryByText("file_write")).not.toBeInTheDocument();
  });
});

describe("AgentApprovalQueuePanel actions", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockApi.listAgentApprovals.mockResolvedValue(response([makeItem()]));
  });

  it("sends the trimmed reason and hides the field after success", async () => {
    const user = userEvent.setup();
    mockApi.decideAgentRunApproval.mockResolvedValue(
      makeItem({ status: "approved" }),
    );
    renderPanel();

    await user.click(await screen.findByRole("button", { name: "Add reason" }));
    expect(
      screen.queryByRole("button", { name: "Add reason" }),
    ).not.toBeInTheDocument();
    await user.type(
      screen.getByPlaceholderText("Reason (optional)…"),
      " verified by ops ",
    );
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(mockApi.decideAgentRunApproval).toHaveBeenCalledWith(
      "run-1",
      "appr-1",
      { status: "approved", reason: "verified by ops" },
    );
    await waitFor(() =>
      expect(
        screen.queryByPlaceholderText("Reason (optional)…"),
      ).not.toBeInTheDocument(),
    );
    // success invalidates the queue
    await waitFor(() =>
      expect(mockApi.listAgentApprovals).toHaveBeenCalledTimes(2),
    );
  });

  it.each([
    ["Approve", "Approving…"],
    ["Request changes", "Requesting…"],
    ["Reject", "Rejecting…"],
  ])("relabels %s while the decision is in flight", async (name, busy) => {
    const user = userEvent.setup();
    mockApi.decideAgentRunApproval.mockReturnValue(new Promise(() => {}));
    renderPanel();

    const button = await screen.findByRole("button", { name });
    await user.click(button);

    await waitFor(() => expect(button).toHaveTextContent(busy));
    expect(button).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add comment" })).toBeDisabled();
  });

  it("shows a posting label while a comment is in flight", async () => {
    const user = userEvent.setup();
    mockApi.commentAgentRunApproval.mockReturnValue(new Promise(() => {}));
    renderPanel();

    await user.click(
      await screen.findByRole("button", { name: "Add comment" }),
    );
    await user.type(
      screen.getByPlaceholderText("Leave a comment without deciding…"),
      "Hold on",
    );
    await user.click(screen.getByRole("button", { name: "Post comment" }));

    expect(
      await screen.findByRole("button", { name: "Posting…" }),
    ).toBeDisabled();
  });

  it("shows a comment error and clears it with the draft on cancel", async () => {
    const user = userEvent.setup();
    mockApi.commentAgentRunApproval.mockRejectedValue(
      new Error("Comment rejected"),
    );
    renderPanel();

    const toggle = await screen.findByRole("button", { name: "Add comment" });
    await user.click(toggle);
    const box = screen.getByPlaceholderText(
      "Leave a comment without deciding…",
    );
    await user.type(box, "Narrow the scope");
    await user.click(screen.getByRole("button", { name: "Post comment" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Comment rejected",
    );
    expect(box).toHaveValue("Narrow the scope");

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByPlaceholderText("Leave a comment without deciding…"),
    ).not.toBeInTheDocument();

    await user.click(toggle);
    expect(
      screen.getByPlaceholderText("Leave a comment without deciding…"),
    ).toHaveValue("");
    expect(screen.queryByText("Comment rejected")).not.toBeInTheDocument();
  });

  it("closes the comment field with the button that opened it", async () => {
    const user = userEvent.setup();
    renderPanel();
    const toggle = await screen.findByRole("button", { name: "Add comment" });
    await user.click(toggle);
    await user.click(toggle);
    expect(
      screen.queryByPlaceholderText("Leave a comment without deciding…"),
    ).not.toBeInTheDocument();
  });

  it("refetches the queue from the retry button", async () => {
    const user = userEvent.setup();
    mockApi.listAgentApprovals
      .mockReset()
      .mockRejectedValueOnce(new Error("Queue unavailable"))
      .mockResolvedValue(response([]));
    renderPanel();

    await user.click(await screen.findByRole("button", { name: "Retry" }));

    expect(
      await screen.findByText("Nothing is waiting for your approval."),
    ).toBeInTheDocument();
    expect(mockApi.listAgentApprovals).toHaveBeenCalledTimes(2);
  });
});
