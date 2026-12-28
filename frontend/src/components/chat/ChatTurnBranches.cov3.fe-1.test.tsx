import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AgentRunTimeline } from "@/components/chat/AgentRunTimeline";
import { ChatTurnItem } from "@/components/chat/ChatTurnItem";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";

import { renderWithProviders } from "@/test/render";

import { makeTurn } from "./tests/chat-thread-fixtures";

vi.mock("@/components/verified-answers/SuggestedKnowledgeCard", () => ({
  SuggestedKnowledgeCard: () => null,
}));

describe("AgentRunTimeline without run data", () => {
  it("shows only the heading when the run query settled empty", () => {
    const agentRun = {
      selectedAgentRunId: "run-1",
      selectedAgentRunQuery: {
        isLoading: false,
        isError: false,
        error: null,
        data: undefined,
        refetch: vi.fn(),
      },
      decideApprovalMutation: { isPending: false },
      handleApprovalDecision: vi.fn(),
    } as unknown as AgentRunTimelineController;

    render(<AgentRunTimeline agentRun={agentRun} canDecideApprovals />);

    expect(screen.getByText("Agent timeline")).toBeInTheDocument();
    expect(screen.queryByText("Loading timeline...")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("ChatTurnItem guidance without a scope", () => {
  it("shows the guidance badge and no scope chip", () => {
    const base = makeTurn(1);
    const turn = {
      ...base,
      response: {
        ...base.response,
        scope_label: null,
        agent_run_status: null,
        trust_metadata: { query_interpretation: { answer_mode: "guidance" } },
      },
    } as unknown as ChatTurn;
    const handlers: ChatTurnHandlers = {
      toggleTrustPanel: vi.fn(),
      copyAnswer: vi.fn(),
      shareAnswer: vi.fn(),
      rateHelpful: vi.fn(),
      reportIssue: vi.fn(),
      regenerate: vi.fn(),
      editQuestion: vi.fn(),
      openKnowledgeHub: vi.fn(),
      previewCitations: vi.fn(),
    };

    renderWithProviders(
      <ul>
        <ChatTurnItem
          turn={turn}
          collectionId={null}
          handlers={handlers}
          isLatestTurn={false}
          regenerateDisabled={false}
          isTrustPanelOpen={false}
          isCopied={false}
          feedbackEnabled={false}
          feedbackRating={null}
        />
      </ul>,
    );

    expect(
      screen.getByText("General help about Rudix, not from your files"),
    ).toBeInTheDocument();
    expect(screen.queryByText("filter_alt")).not.toBeInTheDocument();
  });
});
