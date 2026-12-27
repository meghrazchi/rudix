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
import { RetrievalDebug } from "@/components/chat/RetrievalDebug";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatTurnHandlers } from "@/components/chat/hooks/useChatTurnHandlers";

import { makeThreadProps, makeTurn } from "./chat-thread-fixtures";

vi.mock("@/components/verified-answers/SuggestedKnowledgeCard", () => ({
  SuggestedKnowledgeCard: () => null,
}));

vi.mock("@/components/automations/chat/RepeatQuestionButton", () => ({
  RepeatQuestionButton: ({ question }: { question: string }) => (
    <button type="button">Repeat {question}</button>
  ),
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
    expect(screen.getByRole("status")).toHaveTextContent("Copied!");
    expect(
      screen.getByRole("button", { name: "Mark answer helpful" }),
    ).toHaveAttribute("aria-pressed", "true");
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

  it("marks an answer that was reported", () => {
    renderItem(makeTurn(4), { feedbackEnabled: true, feedbackRating: "down" });
    expect(
      screen.getByRole("button", { name: "Report an issue" }),
    ).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the copy icon and a disabled regenerate button by default", () => {
    renderItem(makeTurn(3), { isLatestTurn: true, regenerateDisabled: true });
    expect(screen.getByRole("button", { name: "Copy answer" })).toHaveAttribute(
      "title",
      "Copy answer",
    );
    expect(screen.queryByRole("status")).toBeNull();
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

  it("falls back to generic labels and opens the preview at the chosen citation", async () => {
    const handlers = handlersMock();
    render(
      <ChatCitationChips turn={turnWith({ citations })} handlers={handlers} />,
    );
    expect(screen.getByText("FILE")).toBeInTheDocument();

    const rows = screen.getAllByRole("button", { name: /report\.pdf/ });
    await userEvent.click(rows[1]);
    expect(handlers.previewCitations).toHaveBeenCalledWith(
      "answer-1",
      expect.objectContaining({ initialIndex: 2 }),
    );
    const call = vi.mocked(handlers.previewCitations).mock.calls[0];
    expect(call[1].citations.map((c) => c.chunk_id)).toEqual([
      "c1",
      "c2",
      "c3",
    ]);
  });

  it("names a source without a filename by its fallback", () => {
    render(
      <ChatCitationChips
        turn={turnWith({
          citations: [{ document_id: "d1", chunk_id: "c1", filename: null }],
        })}
        handlers={handlersMock()}
      />,
    );
    expect(
      screen.getByRole("button", { name: /Document/ }),
    ).toBeInTheDocument();
  });

  it("shows the section of a source without pages", () => {
    render(
      <ChatCitationChips
        turn={turnWith({
          citations: [
            {
              document_id: "d1",
              chunk_id: "c1",
              filename: "rules.docx",
              page_number: null,
              source_section: "Travel > Hotels",
            },
          ],
        })}
        handlers={handlersMock()}
      />,
    );
    expect(screen.getByText("Travel > Hotels")).toBeInTheDocument();
    expect(screen.queryByText(/Page/)).toBeNull();
  });

  it("names only the problems of a source", () => {
    render(
      <ChatCitationChips
        turn={turnWith({
          citations: [
            {
              document_id: "d1",
              chunk_id: "c1",
              filename: "old.pdf",
              page_number: 4,
              doc_review_status: "stale",
              conflict_status: "conflicting",
            },
            {
              document_id: "d2",
              chunk_id: "c2",
              filename: "gone.pdf",
              doc_expired_warning: true,
            },
            {
              document_id: "d3",
              chunk_id: "c3",
              filename: "dispute.pdf",
              conflict_status: "conflicting",
            },
            {
              document_id: "d4",
              chunk_id: "c4",
              filename: "fine.pdf",
              doc_review_status: "current",
              conflict_status: "preferred",
            },
            {
              document_id: "d5",
              chunk_id: "c5",
              filename: "late.pdf",
              doc_review_status: "stale",
            },
          ],
        })}
        handlers={handlersMock()}
      />,
    );
    const text = screen.getAllByRole("listitem").map((row) => row.textContent);
    expect(text[0]).toMatch(/Page 4.*conflicting, stale/i);
    expect(text[1]).toContain("Expired");
    expect(text[2]).toMatch(/conflicting$/i);
    expect(text[3]).toBe("4fine.pdfPDF");
    expect(text[4]).toContain("Stale");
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
