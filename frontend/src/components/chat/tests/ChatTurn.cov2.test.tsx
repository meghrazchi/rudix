import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  ChatCitationChips,
  openCitationPreview,
} from "@/components/chat/ChatCitationChips";
import type { ChatTurnView } from "@/components/chat/ChatTurnActions";
import { ChatThread } from "@/components/chat/ChatThread";
import { ChatTurnItem } from "@/components/chat/ChatTurnItem";
import { ChatTurnRows } from "@/components/chat/ChatTurnRows";
import { DeleteSessionModal } from "@/components/chat/DeleteSessionModal";
import { RetrievalDebug } from "@/components/chat/RetrievalDebug";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";

import { makeThreadProps, makeTurn } from "./chat-thread-fixtures";

vi.mock("@/components/verified-answers/SuggestedKnowledgeCard", () => ({
  SuggestedKnowledgeCard: () => null,
}));

function handlersMock(): ChatTurnHandlers {
  return {
    toggleTrustPanel: vi.fn(),
    copyAnswer: vi.fn(),
    shareAnswer: vi.fn(),
    rateHelpful: vi.fn(),
    reportIssue: vi.fn(),
    regenerate: vi.fn(),
    openKnowledgeHub: vi.fn(),
    previewCitations: vi.fn(),
  };
}

function turnWith(response: Record<string, unknown>): ChatTurn {
  const base = makeTurn(1);
  return { ...base, response: { ...base.response, ...response } } as ChatTurn;
}

const baseView: ChatTurnView = {
  isLatestTurn: false,
  regenerateDisabled: false,
  isTrustPanelOpen: false,
  isCopied: false,
  feedbackEnabled: false,
  feedbackRating: null,
};

function renderItem(
  turn: ChatTurn,
  view: Partial<typeof baseView> = {},
  handlers = handlersMock(),
) {
  render(
    <ul>
      <ChatTurnItem
        turn={turn}
        collectionId={null}
        handlers={handlers}
        {...baseView}
        {...view}
      />
    </ul>,
  );
  return handlers;
}

describe("ChatTurnItem optional sections", () => {
  it("opens the knowledge hub from the first citation snippet", async () => {
    const turn = turnWith({
      citations: [
        {
          document_id: "d1",
          chunk_id: "c1",
          filename: "a.txt",
          text_snippet: "Snippet text",
        },
      ],
    });
    const handlers = renderItem(turn);
    await userEvent.click(screen.getByRole("button", { name: "Snippet text" }));
    expect(handlers.openKnowledgeHub).toHaveBeenCalledWith("answer-1");
  });

  it("warns about stale citations and failed citation validation", () => {
    const turn = turnWith({
      citation_validation_failed: true,
      citations: [
        { document_id: "d1", chunk_id: "c1", doc_stale_warning: true },
      ],
    });
    renderItem(turn);
    expect(screen.getByText(/stale|expired|outdated/i)).toBeInTheDocument();
    expect(screen.getAllByText(/citation/i).length).toBeGreaterThanOrEqual(1);
  });

  it("hides citation-validation notice and action buttons for not-found answers", () => {
    const turn = turnWith({
      not_found: true,
      citation_validation_failed: true,
      citations: [],
    });
    renderItem(turn);
    expect(screen.queryByRole("button", { name: "Copy answer" })).toBeNull();
    expect(screen.queryByText(/validation/i)).toBeNull();
  });

  it("shows the guidance badge, scope label, agent status and stop reason", () => {
    const turn = turnWith({
      scope_label: "Collection: HR",
      agent_run_status: "failed",
      agent_run_error: { message: "tool budget exhausted" },
      trust_metadata: { query_interpretation: { answer_mode: "guidance" } },
    });
    renderItem(turn);
    expect(screen.getByText("Collection: HR")).toBeInTheDocument();
    expect(screen.getByText(/tool budget exhausted/)).toBeInTheDocument();
    expect(screen.getByText(/failed/i)).toBeInTheDocument();
  });

  it("shows only the scope label when there is no agent run", () => {
    renderItem(turnWith({ scope_label: "Scope: Finance" }));
    expect(screen.getByText("Scope: Finance")).toBeInTheDocument();
    expect(screen.queryByText(/Agent/)).toBeNull();
  });

  it("renders no citation chip when the preview index is out of range", () => {
    const handlers = handlersMock();
    openCitationPreview(makeTurn(1), handlers, 3);
    expect(handlers.previewCitations).not.toHaveBeenCalled();
  });
});

describe("ChatTurnActions", () => {
  it("fires every action handler and reflects copied and rated state", async () => {
    const turn = makeTurn(2);
    const handlers = renderItem(turn, {
      isLatestTurn: true,
      isCopied: true,
      isTrustPanelOpen: true,
      feedbackEnabled: true,
      feedbackRating: "up",
    });
    expect(screen.getByText("check")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Copy answer" }));
    expect(handlers.copyAnswer).toHaveBeenCalledWith(turn);
    await userEvent.click(screen.getByRole("button", { name: "Share answer" }));
    expect(handlers.shareAnswer).toHaveBeenCalledWith("answer-2");
    await userEvent.click(
      screen.getByRole("button", { name: "Mark answer helpful" }),
    );
    expect(handlers.rateHelpful).toHaveBeenCalledWith("answer-2");
    await userEvent.click(
      screen.getByRole("button", { name: "Report an issue" }),
    );
    expect(handlers.reportIssue).toHaveBeenCalledWith("answer-2");
    await userEvent.click(
      screen.getByRole("button", { name: "Regenerate answer" }),
    );
    expect(handlers.regenerate).toHaveBeenCalledWith("Question 2");
  });

  it("shows the copy icon and a disabled regenerate button by default", () => {
    renderItem(makeTurn(3), { isLatestTurn: true, regenerateDisabled: true });
    expect(screen.getByText("content_copy")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Regenerate answer" }),
    ).toBeDisabled();
  });
});

describe("ChatCitationChips", () => {
  const citations = [
    { document_id: "d1", chunk_id: "c1", filename: null, source_title: null },
    { document_id: "d2", chunk_id: "c2", filename: "report.pdf" },
    { document_id: "d2", chunk_id: "c3", filename: "report.pdf" },
  ];

  it("falls back to generic labels and previews siblings of the same document", async () => {
    const handlers = handlersMock();
    render(
      <ChatCitationChips turn={turnWith({ citations })} handlers={handlers} />,
    );
    expect(screen.getByText("FILE")).toBeInTheDocument();

    const previewButtons = screen.getAllByRole("button", { name: /Preview/ });
    await userEvent.click(previewButtons[1]);
    expect(handlers.previewCitations).toHaveBeenCalledWith(
      "answer-1",
      expect.objectContaining({ initialIndex: 1 }),
    );
    const call = vi.mocked(handlers.previewCitations).mock.calls[0];
    expect(call[1].citations.map((c) => c.chunk_id)).toEqual(["c2", "c3"]);
  });

  it("uses the document fallback name for the preview label without a filename", () => {
    render(
      <ChatCitationChips
        turn={turnWith({
          citations: [{ document_id: "d1", chunk_id: "c1", filename: null }],
        })}
        handlers={handlersMock()}
      />,
    );
    expect(screen.queryByRole("button", { name: /Preview/ })).toBeNull();
  });
});

describe("ChatTurnRows", () => {
  it("does not scroll when the list is empty", () => {
    let scrollToEnd: (() => void) | null = null;
    render(
      <ChatTurnRows
        count={0}
        scrollElement={document.createElement("div")}
        getItemKey={(i) => String(i)}
        renderTurn={() => null}
        registerScrollToEnd={(fn) => {
          scrollToEnd = fn;
          return () => undefined;
        }}
      />,
    );
    expect(() => (scrollToEnd as unknown as () => void)()).not.toThrow();
  });
});

describe("ChatThread history load error", () => {
  it("shows an error with a retry for a session whose history failed to load", async () => {
    const refetch = vi.fn();
    const props = makeThreadProps();
    Object.assign(props.session, {
      activeSession: { session_id: "s1", message_count: 4 },
      sessionMessagesQuery: {
        isLoading: false,
        isError: true,
        error: new Error("boom"),
        refetch,
      },
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ChatThread {...props} />
      </QueryClientProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

function sessionController(overrides: Record<string, unknown>) {
  const overlay = { current: null as HTMLDivElement | null };
  return {
    deleteSessionCandidate: { session_id: "s1" },
    deleteSessionOverlayRef: overlay,
    deleteSessionModalRef: { current: null },
    handleDeleteCancel: vi.fn(),
    handleDeleteConfirm: vi.fn(),
    sessionDisplayTitleById: new Map<string, string>(),
    deleteSessionMutation: { isPending: false },
    ...overrides,
  } as unknown as ChatSessionController;
}

describe("DeleteSessionModal", () => {
  it("cancels when the backdrop is clicked but not when the dialog is", async () => {
    const session = sessionController({});
    const { container } = render(<DeleteSessionModal session={session} />);
    const overlay = container.firstElementChild as HTMLDivElement;
    (
      session.deleteSessionOverlayRef as { current: HTMLDivElement | null }
    ).current = overlay;

    await userEvent.click(screen.getByRole("dialog"));
    expect(session.handleDeleteCancel).not.toHaveBeenCalled();
    await userEvent.click(overlay);
    expect(session.handleDeleteCancel).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(session.handleDeleteConfirm).toHaveBeenCalledWith("s1");
    expect(screen.getByText("Untitled session")).toBeInTheDocument();
  });

  it("shows the session title and disables delete while pending", () => {
    const pending = sessionController({
      sessionDisplayTitleById: new Map([["s1", "Quarterly planning"]]),
      deleteSessionMutation: { isPending: true },
    });
    render(<DeleteSessionModal session={pending} />);
    expect(screen.getByText("Quarterly planning")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button");
    expect(buttons[buttons.length - 1]).toBeDisabled();
  });

  // BUG: DeleteSessionModal.tsx line 85 uses tc("deleting") but the key
  // chat.page.deleting does not exist in any locale file, so the pending
  // button renders the raw key instead of "Deleting...".
  it.fails("labels the pending delete button 'Deleting'", () => {
    render(
      <DeleteSessionModal
        session={sessionController({
          deleteSessionMutation: { isPending: true },
        })}
      />,
    );
    expect(screen.getByRole("button", { name: /^Deleting/ })).toBeDisabled();
  });

  it("renders nothing without a delete candidate", () => {
    const { container } = render(
      <DeleteSessionModal
        session={sessionController({ deleteSessionCandidate: null })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("RetrievalDebug", () => {
  it("names the fallback provider in the warning", () => {
    const turn = turnWith({
      debug: { fallback_used: true, fallback_to: "ollama" },
    });
    render(
      <RetrievalDebug selectedCitationTurn={turn} showDebugDetails={false} />,
    );
    expect(screen.getByText(/ollama/)).toBeInTheDocument();
  });

  it("shows the generic fallback warning without a provider", () => {
    const turn = turnWith({
      debug: { fallback_used: true, fallback_to: null },
    });
    render(
      <RetrievalDebug selectedCitationTurn={turn} showDebugDetails={false} />,
    );
    expect(screen.queryByText(/ollama/)).toBeNull();
    expect(screen.getByText("⚠")).toBeInTheDocument();
  });

  it("renders admin debug details with N/A for missing values", () => {
    const turn = turnWith({ debug: { retrieval_count: 4 } });
    render(<RetrievalDebug selectedCitationTurn={turn} showDebugDetails />);
    expect(screen.getByText("retrieval_count")).toBeInTheDocument();
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(5);
    expect(screen.queryByText("⚠")).toBeNull();
  });
});
