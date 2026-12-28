import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  feedbackModal: null as null | Record<string, unknown>,
  trustModal: null as null | Record<string, unknown>,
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

import { ChatFeedbackModals } from "@/components/chat/ChatFeedbackModals";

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
