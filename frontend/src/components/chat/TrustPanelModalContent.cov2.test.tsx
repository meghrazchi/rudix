import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  panelProps: null as null | Record<string, unknown>,
}));

vi.mock("@/components/chat/AnswerTrustPanel", () => ({
  AnswerTrustPanel: (props: Record<string, unknown>) => {
    h.panelProps = props;
    return <div data-testid="trust-panel" />;
  },
}));

import { TrustPanelModalContent } from "@/components/chat/TrustPanelModalContent";

import { makeTurn } from "./tests/chat-thread-fixtures";

function setup(opts: { feedbackEnabled?: boolean; showDebug?: boolean } = {}) {
  const turn = makeTurn(1);
  turn.response.citations = [
    { document_id: "d1", chunk_id: "c1" },
    { document_id: "d1", chunk_id: "c2" },
    { document_id: "d2", chunk_id: "c3" },
  ] as never;
  const overlayRef = { current: null as HTMLDivElement | null };
  const session = { setSelectedResponseMessageId: vi.fn() };
  const panel = {
    setIsKnowledgeHubOpen: vi.fn(),
    setPreviewCitationSet: vi.fn(),
  };
  const feedback = {
    chatFeedbackEnabled: opts.feedbackEnabled ?? true,
    setTrustPanelFeedbackMessageId: vi.fn(),
    setTrustPanelFeedbackContext: vi.fn(),
  };
  const overlays = {
    trustPanelOverlayRef: overlayRef,
    trustPanelModalRef: { current: null },
    setOpenTrustPanelMessageId: vi.fn(),
    setSaveKnowledgeCardMessageId: vi.fn(),
  };
  const view = render(
    <TrustPanelModalContent
      openTrustPanelTurn={turn}
      showDebugDetails={opts.showDebug ?? false}
      session={session as never}
      panel={panel as never}
      feedback={feedback as never}
      overlays={overlays as never}
    />,
  );
  overlayRef.current = view.container.firstElementChild as HTMLDivElement;
  return { turn, session, panel, feedback, overlays, overlayRef };
}

beforeEach(() => {
  h.panelProps = null;
});

describe("TrustPanelModalContent", () => {
  it("closes on backdrop click but not on dialog click", async () => {
    const ctx = setup();
    await screen.findByTestId("trust-panel");
    await userEvent.click(screen.getByRole("dialog"));
    expect(ctx.overlays.setOpenTrustPanelMessageId).not.toHaveBeenCalled();
    await userEvent.click(ctx.overlayRef.current as HTMLElement);
    expect(ctx.overlays.setOpenTrustPanelMessageId).toHaveBeenCalledWith(null);
  });

  it("closes from the header button and saves a knowledge card", async () => {
    const ctx = setup();
    await screen.findByTestId("trust-panel");
    await userEvent.click(
      screen.getByRole("button", { name: /close answer explanation/i }),
    );
    expect(ctx.overlays.setOpenTrustPanelMessageId).toHaveBeenCalledWith(null);
    await userEvent.click(
      screen.getByTestId("trust-panel-save-knowledge-card-btn"),
    );
    expect(ctx.overlays.setSaveKnowledgeCardMessageId).toHaveBeenCalledWith(
      "answer-1",
    );
    (h.panelProps?.onSaveAsKnowledgeCard as () => void)();
    expect(ctx.overlays.setSaveKnowledgeCardMessageId).toHaveBeenCalledTimes(2);
  });

  it("opens a citation preview with same-document siblings", async () => {
    const ctx = setup({ showDebug: true });
    await screen.findByTestId("trust-panel");
    expect(h.panelProps?.showInterpretationDetails).toBe(true);
    const siblingTarget = ctx.turn.response.citations[1];
    (h.panelProps?.onOpenCitation as (c: unknown) => void)(siblingTarget);
    expect(ctx.session.setSelectedResponseMessageId).toHaveBeenCalledWith(
      "answer-1",
    );
    expect(ctx.panel.setIsKnowledgeHubOpen).toHaveBeenCalledWith(false);
    expect(ctx.panel.setPreviewCitationSet).toHaveBeenCalledWith({
      citations: [
        ctx.turn.response.citations[0],
        ctx.turn.response.citations[1],
      ],
      initialIndex: 1,
    });
  });

  it("previews a citation that is not part of the response on its own", async () => {
    const ctx = setup();
    await screen.findByTestId("trust-panel");
    const foreign = { document_id: "other", chunk_id: "x" };
    (h.panelProps?.onOpenCitation as (c: unknown) => void)(foreign);
    expect(ctx.panel.setPreviewCitationSet).toHaveBeenCalledWith({
      citations: [foreign],
      initialIndex: 0,
    });
  });

  it("routes issue reports to the feedback controller when feedback is enabled", async () => {
    const ctx = setup();
    await screen.findByTestId("trust-panel");
    const context = { warnings: [], traceId: null };
    (h.panelProps?.onReportIssue as (c: unknown) => void)(context);
    expect(ctx.feedback.setTrustPanelFeedbackMessageId).toHaveBeenCalledWith(
      "answer-1",
    );
    expect(ctx.feedback.setTrustPanelFeedbackContext).toHaveBeenCalledWith(
      context,
    );
  });

  it("offers no issue reporting when feedback is disabled", async () => {
    setup({ feedbackEnabled: false });
    await screen.findByTestId("trust-panel");
    expect(h.panelProps?.onReportIssue).toBeUndefined();
  });
});
