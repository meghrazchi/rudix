import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/chat/AgentRunTimeline", () => ({
  AgentRunTimeline: ({
    canDecideApprovals,
  }: {
    canDecideApprovals: boolean;
  }) => <div data-testid="agent-timeline">{String(canDecideApprovals)}</div>,
}));
vi.mock("@/components/chat/RetrievalDebug", () => ({
  RetrievalDebug: ({ showDebugDetails }: { showDebugDetails: boolean }) => (
    <div data-testid="retrieval-debug">{String(showDebugDetails)}</div>
  ),
}));

import { KnowledgeHub } from "@/components/chat/KnowledgeHub";
import type { ChatTurn } from "@/components/chat/chat-types";

import { makeTurn } from "./tests/chat-thread-fixtures";

function turnWith(response: Record<string, unknown>): ChatTurn {
  const base = makeTurn(1);
  return { ...base, response: { ...base.response, ...response } } as ChatTurn;
}

function renderHub(turn: ChatTurn | null) {
  const panel = {
    setPreviewCitationSet: vi.fn(),
    setIsKnowledgeHubOpen: vi.fn(),
  };
  render(
    <KnowledgeHub
      panel={panel as never}
      agentRun={{} as never}
      selectedCitationTurn={turn}
      canDecideApprovals
      showDebugDetails
    />,
  );
  return panel;
}

const citations = [
  {
    document_id: "d1",
    chunk_id: "c1",
    filename: "a.pdf",
    page_number: 2,
    score: 0.9,
  },
  {
    document_id: "d1",
    chunk_id: "c2",
    filename: "a.pdf",
    page_number: null,
    score: 0.7,
  },
  {
    document_id: "d2",
    chunk_id: "c3",
    filename: null,
    page_number: 5,
    score: 0.5,
  },
];

describe("KnowledgeHub states", () => {
  it("asks for a question first when no turn is selected", () => {
    renderHub(null);
    expect(screen.getByText(/ask a question/i)).toBeInTheDocument();
    expect(screen.getByTestId("agent-timeline")).toHaveTextContent("true");
    expect(screen.getByTestId("retrieval-debug")).toHaveTextContent("true");
  });

  it("explains not-found answers", () => {
    renderHub(turnWith({ not_found: true, citations: [] }));
    expect(
      screen.getByText(/your files do not contain an answer/i),
    ).toBeInTheDocument();
  });

  it("explains an answer that has no citations", () => {
    renderHub(turnWith({ citations: [] }));
    expect(
      screen.getByText("This answer names no sources."),
    ).toBeInTheDocument();
  });
});

describe("KnowledgeHub sources list", () => {
  it("lists every citation and opens a preview with its number in the answer", async () => {
    const turn = turnWith({ citations });
    const panel = renderHub(turn);
    expect(screen.getAllByText("a.pdf")).toHaveLength(2);
    expect(screen.getByText("Unknown document")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /pipeline/i })).toBeInTheDocument();

    await userEvent.click(screen.getAllByRole("button", { name: /a\.pdf/ })[1]);
    expect(panel.setPreviewCitationSet).toHaveBeenCalledWith({
      citations,
      initialIndex: 1,
    });
    expect(panel.setIsKnowledgeHubOpen).toHaveBeenCalledWith(false);
  });

  it("shows the section of a source without pages", () => {
    renderHub(
      turnWith({
        citations: [
          { ...citations[2], page_number: null, source_section: "Travel" },
        ],
      }),
    );
    expect(screen.getByText("Travel")).toBeInTheDocument();
  });

  it("hides the pipeline link when the response has no identifiers", () => {
    renderHub(
      turnWith({
        message_id: "",
        debug: null,
        citations: [{ ...citations[2], document_id: "" }],
      }),
    );
    expect(screen.queryByRole("link", { name: /pipeline/i })).toBeNull();
  });
});

describe("KnowledgeHub conflicts", () => {
  const conflictTurn = () =>
    turnWith({
      conflict_detected: true,
      agreement_level: "conflicting",
      conflict_summary: "Sources disagree",
      preferred_document_ids: ["d1"],
      conflicting_document_ids: ["d2"],
      citations,
    });

  it("groups preferred and conflicting sources and previews them", async () => {
    const panel = renderHub(conflictTurn());
    expect(screen.getByText("Sources disagree")).toBeInTheDocument();
    const preferred = screen.getAllByRole("button", { name: /a\.pdf/ });
    await userEvent.click(preferred[0]);
    expect(panel.setPreviewCitationSet).toHaveBeenLastCalledWith({
      citations,
      initialIndex: 0,
    });
    await userEvent.click(
      screen.getByRole("button", { name: /Unknown document/ }),
    );
    expect(panel.setPreviewCitationSet).toHaveBeenLastCalledWith({
      citations,
      initialIndex: 2,
    });
    expect(panel.setIsKnowledgeHubOpen).toHaveBeenCalledTimes(2);
  });

  it("falls back to generic names and omits missing pages in both groups", () => {
    renderHub(
      turnWith({
        conflict_detected: true,
        agreement_level: "conflicting",
        conflict_summary: null,
        preferred_document_ids: ["p"],
        conflicting_document_ids: ["q"],
        citations: [
          {
            document_id: "p",
            chunk_id: "c1",
            filename: null,
            page_number: null,
          },
          {
            document_id: "q",
            chunk_id: "c2",
            filename: "q.pdf",
            page_number: null,
          },
        ],
      }),
    );
    expect(
      screen.getByRole("button", { name: /Unknown document/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /q\.pdf/ })).toBeInTheDocument();
    expect(screen.queryByText(/Page/)).toBeNull();
  });

  it("omits the summary when none exists", () => {
    renderHub(
      turnWith({
        conflict_detected: true,
        agreement_level: "partial",
        conflict_summary: null,
        preferred_document_ids: [],
        conflicting_document_ids: [],
        citations: [],
      }),
    );
    expect(screen.queryByText("Sources disagree")).toBeNull();
  });
});
