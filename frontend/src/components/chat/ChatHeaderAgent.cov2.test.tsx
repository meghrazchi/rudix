import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const exportMocks = vi.hoisted(() => ({
  copyToClipboard: vi.fn(),
  downloadMarkdown: vi.fn(),
}));

vi.mock("@/lib/export-utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/export-utils")>()),
  copyToClipboard: exportMocks.copyToClipboard,
  downloadMarkdown: exportMocks.downloadMarkdown,
}));

import { AgentRunTimeline } from "@/components/chat/AgentRunTimeline";
import { ChatHeader } from "@/components/chat/ChatHeader";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import type { ChatOverlaysController } from "@/components/chat/hooks/useChatOverlays";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import { ApiClientError } from "@/lib/api/errors";

import { makeTurns } from "./tests/chat-thread-fixtures";

beforeEach(() => {
  exportMocks.copyToClipboard.mockReset();
  exportMocks.downloadMarkdown.mockReset();
});

function headerSession(over: Record<string, unknown>) {
  return {
    activeSession: {
      session_id: "s1",
      message_count: 2,
      updated_at: "2026-05-14T10:00:00Z",
    },
    activeSessionDisplayTitle: "Budget Review",
    activeSessionId: "s1",
    thread: makeTurns(1),
    ...over,
  } as unknown as ChatSessionController;
}

describe("ChatHeader actions", () => {
  it("has no actions while the messages are not there yet", () => {
    render(
      <ChatHeader
        session={headerSession({ thread: [] })}
        overlays={{} as ChatOverlaysController}
      />,
    );
    expect(screen.getByRole("heading")).toHaveTextContent("Budget Review");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("names a chat that has no title yet", () => {
    render(
      <ChatHeader
        session={headerSession({ activeSessionDisplayTitle: null })}
        overlays={{} as ChatOverlaysController}
      />,
    );
    expect(
      screen.getByRole("heading", { name: /untitled/i }),
    ).toBeInTheDocument();
  });

  it("copies, exports and shares the transcript", async () => {
    const setIsShareModalOpen = vi.fn();
    render(
      <ChatHeader
        session={headerSession({})}
        overlays={{ setIsShareModalOpen } as unknown as ChatOverlaysController}
      />,
    );
    const openMenu = () =>
      userEvent.click(screen.getByRole("button", { name: "Chat actions" }));
    await openMenu();
    await userEvent.click(
      screen.getByRole("button", {
        name: /copy transcript/i,
      }),
    );
    expect(
      screen.queryByRole("button", { name: /copy transcript/i }),
    ).toBeNull();
    expect(exportMocks.copyToClipboard).toHaveBeenCalledTimes(1);
    expect(exportMocks.copyToClipboard.mock.calls[0][0]).toContain(
      "Question 0",
    );

    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: /download as/i }));
    expect(exportMocks.downloadMarkdown).toHaveBeenCalledWith(
      expect.stringContaining("Answer 0"),
      "Budget Review.md",
    );

    await openMenu();
    await userEvent.click(
      screen.getByRole("button", { name: /share session/i }),
    );
    expect(setIsShareModalOpen).toHaveBeenCalledWith(true);
  });

  it("names an untitled export 'chat.md' and hides actions for empty threads", async () => {
    const { rerender } = render(
      <ChatHeader
        session={headerSession({ activeSessionDisplayTitle: null })}
        overlays={
          { setIsShareModalOpen: vi.fn() } as unknown as ChatOverlaysController
        }
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Untitled session" }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Chat actions" }));
    await userEvent.click(screen.getByRole("button", { name: /download as/i }));
    expect(exportMocks.downloadMarkdown.mock.calls[0][1]).toBe("chat.md");

    rerender(
      <ChatHeader
        session={headerSession({ thread: [], activeSession: null })}
        overlays={
          { setIsShareModalOpen: vi.fn() } as unknown as ChatOverlaysController
        }
      />,
    );
    expect(screen.queryByRole("button", { name: "Chat actions" })).toBeNull();
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("exports a thread whose session is not in the loaded list", () => {
    render(
      <ChatHeader
        session={headerSession({ activeSession: null })}
        overlays={
          { setIsShareModalOpen: vi.fn() } as unknown as ChatOverlaysController
        }
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Budget Review" }),
    ).not.toHaveAttribute("title");
    expect(
      screen.getByRole("button", { name: "Chat actions" }),
    ).toBeInTheDocument();
  });
});

function agentRun(over: Record<string, unknown>) {
  return {
    selectedAgentRunId: "run-12345678-abcd",
    selectedAgentRunQuery: {
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
      data: null,
    },
    decideApprovalMutation: { isPending: false, isError: false, error: null },
    handleApprovalDecision: vi.fn(),
    ...over,
  } as unknown as AgentRunTimelineController;
}

const runData = {
  run_id: "run-12345678-abcd",
  status: "running",
  approvals: [
    {
      approval_id: "ap-1",
      status: "pending",
      request_summary: null,
    },
    { approval_id: "ap-2", status: "approved", request_summary: "done" },
  ],
  steps: [
    {
      step_id: "st-1",
      sequence: 1,
      step_name: "plan",
      status: "ok",
      duration_ms: 12,
    },
    {
      step_id: "st-2",
      sequence: 2,
      step_name: "act",
      status: "pending",
      duration_ms: null,
    },
  ],
};

describe("AgentRunTimeline", () => {
  it("renders nothing without a selected run", () => {
    const { container } = render(
      <AgentRunTimeline
        agentRun={agentRun({ selectedAgentRunId: null })}
        canDecideApprovals
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a retryable error when the run fails to load", async () => {
    const refetch = vi.fn();
    const error = new ApiClientError({
      status: 500,
      code: "boom",
      message: "Run lookup failed",
      details: null,
      requestId: null,
      userMessage: "Run lookup failed",
      actionMessage: null,
      retryable: true,
    });
    render(
      <AgentRunTimeline
        agentRun={agentRun({
          selectedAgentRunQuery: {
            isLoading: false,
            isError: true,
            error,
            refetch,
            data: null,
          },
        })}
        canDecideApprovals
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("decides pending approvals and lists steps with durations", async () => {
    const handleApprovalDecision = vi.fn();
    render(
      <AgentRunTimeline
        agentRun={agentRun({
          handleApprovalDecision,
          selectedAgentRunQuery: {
            isLoading: false,
            isError: false,
            error: null,
            refetch: vi.fn(),
            data: runData,
          },
        })}
        canDecideApprovals
      />,
    );
    expect(screen.getByText(/1\. plan/)).toBeInTheDocument();
    expect(screen.getByText(/ok • 12ms/)).toBeInTheDocument();
    expect(screen.getByText("pending")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(handleApprovalDecision).toHaveBeenLastCalledWith({
      runId: "run-12345678-abcd",
      approvalId: "ap-1",
      status: "approved",
    });
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(handleApprovalDecision).toHaveBeenLastCalledWith({
      runId: "run-12345678-abcd",
      approvalId: "ap-1",
      status: "rejected",
    });
  });

  it("hides decision buttons without permission and surfaces decision errors", () => {
    const error = new ApiClientError({
      status: 403,
      code: "forbidden",
      message: "Not allowed to decide",
      details: null,
      requestId: null,
      userMessage: "Not allowed to decide",
      actionMessage: null,
      retryable: false,
    });
    render(
      <AgentRunTimeline
        agentRun={agentRun({
          decideApprovalMutation: { isPending: false, isError: true, error },
          selectedAgentRunQuery: {
            isLoading: false,
            isError: false,
            error: null,
            refetch: vi.fn(),
            data: runData,
          },
        })}
        canDecideApprovals={false}
      />,
    );
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByText(/Not allowed to decide/)).toBeInTheDocument();
  });

  it("shows a loading state while the run loads", () => {
    render(
      <AgentRunTimeline
        agentRun={agentRun({
          selectedAgentRunQuery: {
            isLoading: true,
            isError: false,
            error: null,
            refetch: vi.fn(),
            data: null,
          },
        })}
        canDecideApprovals
      />,
    );
    expect(screen.getByRole("status")).toBeInTheDocument();
  });
});
