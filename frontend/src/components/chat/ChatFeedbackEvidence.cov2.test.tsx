import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  feedbackModal: null as null | Record<string, unknown>,
  trustModal: null as null | Record<string, unknown>,
  clipboard: vi.fn(async () => undefined),
}));

vi.mock("@/components/chat/FeedbackModal", () => ({
  FeedbackModal: (props: Record<string, unknown>) => {
    h.feedbackModal = props;
    return <div data-testid="feedback-modal" />;
  },
}));
vi.mock("@/components/chat/TrustPanelFeedbackModal", () => ({
  TrustPanelFeedbackModal: (props: Record<string, unknown>) => {
    h.trustModal = props;
    return <div data-testid="trust-feedback-modal" />;
  },
}));
vi.mock("@/components/chat/CitationDetails", () => ({
  CitationDetails: () => <div data-testid="citation-details" />,
}));
vi.mock("@/components/chat/KnowledgeHub", () => ({
  KnowledgeHub: () => <div data-testid="knowledge-hub" />,
}));
vi.mock("@/lib/export-utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/export-utils")>()),
  copyToClipboard: h.clipboard,
}));

import { ChatFeedbackModals } from "@/components/chat/ChatFeedbackModals";
import { EvidenceAside } from "@/components/chat/EvidenceAside";
import { ApiClientError } from "@/lib/api/errors";

import { makeTurn } from "./tests/chat-thread-fixtures";

type Mutation = { mutate: ReturnType<typeof vi.fn>; isPending: boolean };

function mutation(): Mutation {
  return {
    mutate: vi.fn((_vars: unknown, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.();
    }),
    isPending: false,
  };
}

function feedbackController(over: Record<string, unknown> = {}) {
  return {
    chatFeedbackEnabled: true,
    feedbackModalMessageId: null,
    setFeedbackModalMessageId: vi.fn(),
    feedbackByMessageId: {},
    feedbackSubmitMutation: mutation(),
    feedbackDeleteMutation: mutation(),
    trustPanelFeedbackMessageId: null,
    setTrustPanelFeedbackMessageId: vi.fn(),
    trustPanelFeedbackContext: null,
    setTrustPanelFeedbackContext: vi.fn(),
    trustPanelFeedbackMutation: mutation(),
    ...over,
  };
}

beforeEach(() => {
  h.feedbackModal = null;
  h.trustModal = null;
  h.clipboard.mockClear();
});

describe("ChatFeedbackModals message feedback", () => {
  it("passes existing feedback through and submits a downvote", () => {
    const feedback = feedbackController({
      feedbackModalMessageId: "m1",
      feedbackByMessageId: {
        m1: { reason: "other", category: "wrong_answer", comment: "bad" },
      },
    });
    render(<ChatFeedbackModals feedback={feedback as never} thread={[]} />);
    expect(h.feedbackModal).toMatchObject({
      existingReason: "other",
      existingCategory: "wrong_answer",
      existingComment: "bad",
    });
    (h.feedbackModal?.onSubmit as (...a: unknown[]) => void)(
      "other",
      "c",
      "wrong_answer",
    );
    expect(feedback.feedbackSubmitMutation.mutate).toHaveBeenCalledWith(
      {
        messageId: "m1",
        rating: "down",
        reason: "other",
        comment: "c",
        category: "wrong_answer",
      },
      expect.any(Object),
    );
    expect(feedback.setFeedbackModalMessageId).toHaveBeenCalledWith(null);
  });

  it("deletes feedback and closes", () => {
    const feedback = feedbackController({ feedbackModalMessageId: "m1" });
    render(<ChatFeedbackModals feedback={feedback as never} thread={[]} />);
    expect(h.feedbackModal?.existingReason).toBeUndefined();
    (h.feedbackModal?.onDelete as () => void)();
    expect(feedback.feedbackDeleteMutation.mutate).toHaveBeenCalledWith(
      "m1",
      expect.any(Object),
    );
    (h.feedbackModal?.onClose as () => void)();
    expect(feedback.setFeedbackModalMessageId).toHaveBeenCalledTimes(2);
  });

  it("renders nothing when feedback is disabled", () => {
    const feedback = feedbackController({
      chatFeedbackEnabled: false,
      feedbackModalMessageId: "m1",
    });
    render(<ChatFeedbackModals feedback={feedback as never} thread={[]} />);
    expect(screen.queryByTestId("feedback-modal")).toBeNull();
  });
});

describe("ChatFeedbackModals trust panel feedback", () => {
  const context = {
    warnings: ["stale"],
    traceId: "t1",
    trustScore: 0.4,
    trustLevel: "low",
  };

  it("builds citation refs from the thread and submits with the turn evidence", () => {
    const turn = makeTurn(1);
    turn.response.citations = [
      { document_id: "d1", chunk_id: "c1", source_title: "Title" },
      { document_id: "d2", chunk_id: "c2", filename: "f.pdf" },
      { document_id: "d3", chunk_id: "c3" },
    ] as never;
    const feedback = feedbackController({
      trustPanelFeedbackMessageId: "answer-1",
      trustPanelFeedbackContext: context,
    });
    render(<ChatFeedbackModals feedback={feedback as never} thread={[turn]} />);
    expect(h.trustModal?.citations).toEqual([
      { document_id: "d1", chunk_id: "c1", title: "Title" },
      { document_id: "d2", chunk_id: "c2", title: "f.pdf" },
      { document_id: "d3", chunk_id: "c3", title: "Unknown source" },
    ]);
    expect(h.trustModal?.activeWarnings).toEqual(["stale"]);

    (h.trustModal?.onSubmit as (p: unknown) => void)({
      category: "bad_citation",
      comment: "x",
      selectedCitationIds: ["d1"],
      traceId: "t1",
      trustScore: 0.4,
      trustLevel: "low",
    });
    expect(feedback.trustPanelFeedbackMutation.mutate).toHaveBeenCalledWith(
      expect.objectContaining({
        messageId: "answer-1",
        category: "bad_citation",
        selectedCitationIds: ["d1"],
        citations: turn.response.citations,
      }),
    );

    (h.trustModal?.onClose as () => void)();
    expect(feedback.setTrustPanelFeedbackMessageId).toHaveBeenCalledWith(null);
    expect(feedback.setTrustPanelFeedbackContext).toHaveBeenCalledWith(null);
  });

  it("falls back to empty evidence when the turn is not in the thread", () => {
    const feedback = feedbackController({
      trustPanelFeedbackMessageId: "gone",
      trustPanelFeedbackContext: context,
    });
    render(<ChatFeedbackModals feedback={feedback as never} thread={[]} />);
    expect(h.trustModal?.citations).toEqual([]);
    (h.trustModal?.onSubmit as (p: unknown) => void)({
      category: null,
      comment: null,
      selectedCitationIds: [],
      traceId: null,
      trustScore: null,
      trustLevel: null,
    });
    expect(feedback.trustPanelFeedbackMutation.mutate).toHaveBeenCalledWith(
      expect.objectContaining({
        citations: [],
        debug: null,
        trustMetadata: null,
      }),
    );
  });
});

function panel(over: Record<string, unknown> = {}) {
  return {
    isKnowledgeHubOpen: false,
    previewCitationSet: null,
    setIsKnowledgeHubOpen: vi.fn(),
    setPreviewCitationSet: vi.fn(),
    copiedCitationLinkKey: null,
    setCopiedCitationLinkKey: vi.fn(),
    citationDownloadMutation: {
      isPending: false,
      isError: false,
      error: null,
      mutate: vi.fn(),
    },
    selectedCitationDocumentCount: 0,
    activePreviewCitation: null,
    activePreviewCitationSourceHref: null,
    isActivePreviewCitationSourceExternal: false,
    activePreviewCitationKey: null,
    ...over,
  };
}

function renderAside(
  panelOver: Record<string, unknown> = {},
  turn: ReturnType<typeof makeTurn> | null = null,
) {
  const p = panel(panelOver);
  render(
    <EvidenceAside
      panel={p as never}
      agentRun={{} as never}
      selectedCitationTurn={turn}
      canDecideApprovals={false}
      showDebugDetails={false}
    />,
  );
  return p;
}

describe("EvidenceAside knowledge hub mode", () => {
  it("shows placeholder metrics without a selected turn and closes the hub", async () => {
    const p = renderAside({ isKnowledgeHubOpen: true });
    expect(screen.getByTestId("knowledge-hub")).toBeInTheDocument();
    expect(screen.getAllByText("—")).toHaveLength(2);
    await userEvent.click(
      screen.getByRole("button", { name: /close knowledge hub/i }),
    );
    expect(p.setIsKnowledgeHubOpen).toHaveBeenCalledWith(false);
    expect(p.setPreviewCitationSet).toHaveBeenCalledWith(null);
  });

  it.each([
    ["high", /high/i],
    ["medium", /medium/i],
    ["low", /low/i],
  ])("shows the %s confidence label and a padded source count", (cat, re) => {
    const turn = makeTurn(1);
    turn.response.confidence_category = cat as never;
    renderAside({ selectedCitationDocumentCount: 3 }, turn);
    expect(screen.getByText(re, { selector: "p.text-lg" })).toBeInTheDocument();
    expect(screen.getByText("03")).toBeInTheDocument();
  });
});

describe("EvidenceAside citation mode", () => {
  const citation = { document_id: "d1", chunk_id: "c1" };

  it("copies the link, flips the label and clears it after the timeout", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const p = renderAside({
        activePreviewCitation: citation,
        activePreviewCitationSourceHref: "/documents/d1",
        activePreviewCitationKey: "k1",
      });
      await userEvent.click(
        screen.getByRole("button", { name: /copy link/i }),
        { advanceTimers: vi.advanceTimersByTime } as never,
      );
      await waitFor(() =>
        expect(p.setCopiedCitationLinkKey).toHaveBeenCalledWith("k1"),
      );
      expect(h.clipboard).toHaveBeenCalledWith(
        expect.stringContaining("/documents/d1"),
      );
      await vi.advanceTimersByTimeAsync(1800);
      expect(p.setCopiedCitationLinkKey).toHaveBeenLastCalledWith(null);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does nothing on copy without a link or key", async () => {
    renderAside({ activePreviewCitation: citation });
    // both keys are null, so the label reads as already copied
    await userEvent.click(screen.getByRole("button", { name: /copied/i }));
    expect(h.clipboard).not.toHaveBeenCalled();
  });

  it("shows the copied label and an external source link", () => {
    renderAside({
      activePreviewCitation: citation,
      activePreviewCitationSourceHref: "https://example.com/x",
      isActivePreviewCitationSourceExternal: true,
      activePreviewCitationKey: "k1",
      copiedCitationLinkKey: "k1",
    });
    expect(screen.getByText(/copied/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /open source/i })).toHaveAttribute(
      "href",
      "https://example.com/x",
    );
  });

  it("falls back to # for a missing external href and internal href", () => {
    const { unmount } = render(<div />);
    unmount();
    renderAside({
      activePreviewCitation: citation,
      isActivePreviewCitationSourceExternal: true,
    });
    expect(screen.getByRole("link", { name: /open source/i })).toHaveAttribute(
      "href",
      "#",
    );
  });

  it("uses an internal link, downloads, reports download errors and returns to the hub", async () => {
    const error = new ApiClientError({
      status: 500,
      code: "x",
      message: "Download failed hard",
      details: null,
      requestId: null,
      userMessage: "Download failed hard",
      actionMessage: null,
      retryable: false,
    });
    const p = renderAside({
      activePreviewCitation: citation,
      activePreviewCitationSourceHref: null,
      citationDownloadMutation: {
        isPending: false,
        isError: true,
        error,
        mutate: vi.fn(),
      },
    });
    expect(screen.getByRole("link", { name: /open source/i })).toHaveAttribute(
      "href",
      "#",
    );
    expect(screen.getByText("Download failed hard")).toBeInTheDocument();
    expect(screen.getByTestId("citation-details")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /download/i }));
    expect(p.citationDownloadMutation.mutate).toHaveBeenCalledWith(citation);
    await userEvent.click(
      screen.getByRole("button", { name: /collection insights/i }),
    );
    expect(p.setPreviewCitationSet).toHaveBeenCalledWith(null);
    expect(p.setIsKnowledgeHubOpen).toHaveBeenCalledWith(true);
  });

  it("disables the download button while downloading", () => {
    renderAside({
      activePreviewCitation: citation,
      citationDownloadMutation: {
        isPending: true,
        isError: false,
        error: null,
        mutate: vi.fn(),
      },
    });
    expect(screen.getByRole("button", { name: /downloading/i })).toBeDisabled();
  });
});
