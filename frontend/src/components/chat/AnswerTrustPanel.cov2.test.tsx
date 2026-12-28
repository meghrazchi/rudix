import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnswerTrustPanel } from "@/components/chat/AnswerTrustPanel";
import { trackFeatureEvent } from "@/lib/analytics";
import type { ChatDebugResponse } from "@/lib/api/chat";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn().mockResolvedValue(undefined),
}));

function panelProps(
  over: Partial<Parameters<typeof AnswerTrustPanel>[0]> = {},
): Parameters<typeof AnswerTrustPanel>[0] {
  return {
    messageId: "msg-1",
    confidenceScore: 0.5,
    confidenceCategory: "medium",
    confidenceExplanation: null,
    citationValidationFailed: false,
    verificationFailed: false,
    sourceFreshnessWarning: false,
    sourceFreshnessWarningReason: null,
    policyApplied: false,
    policyOutcome: null,
    policyViolatedRules: [],
    policyWarningFlags: [],
    policyDisclaimer: null,
    citations: [],
    debug: null,
    onOpenCitation: vi.fn(),
    ...over,
  } as Parameters<typeof AnswerTrustPanel>[0];
}

beforeEach(() => {
  vi.mocked(trackFeatureEvent).mockClear();
});

describe("AnswerTrustPanel without trust metadata", () => {
  it("renders compactly without a header and skips diagnostics telemetry", () => {
    render(<AnswerTrustPanel {...panelProps({ hideHeader: true })} />);
    expect(screen.getByTestId("trust-panel-msg-1")).toHaveClass("mt-0");
    expect(screen.getByTestId("trust-panel-msg-1")).not.toHaveClass("mt-2");
    const events = vi.mocked(trackFeatureEvent).mock.calls.map((c) => c[0]);
    expect(events).toContain("feature.chat.trust_panel_opened");
    expect(events).not.toContain("feature.chat.retrieval_diagnostics_viewed");
  });

  it("falls back to debug data for the retrieval summary and verification", () => {
    const debug = {
      latencies_ms: {},
      retrieval_count: 6,
      selected_count: 3,
      rerank_applied: false,
      embedding_model: "embed",
      llm_model: "model-x",
      grounded_verification_applied: true,
    } as unknown as ChatDebugResponse;
    render(
      <AnswerTrustPanel
        {...panelProps({ debug, showInterpretationDetails: true })}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Technical" }));
    const events = vi.mocked(trackFeatureEvent).mock.calls.map((c) => c[0]);
    expect(events).toContain("feature.chat.retrieval_diagnostics_viewed");
    expect(screen.getByText("model-x")).toBeInTheDocument();
  });

  it("leaves out the retrieval details when there are none", () => {
    render(
      <AnswerTrustPanel {...panelProps({ showInterpretationDetails: true })} />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Technical" }));
    expect(screen.queryByText(/retrieval diagnostics/i)).toBeNull();
  });

  it("uses the shadowed card styling when the header is shown", () => {
    render(<AnswerTrustPanel {...panelProps()} />);
    expect(screen.getByTestId("trust-panel-msg-1")).toHaveClass("mt-2");
  });
});

describe("AnswerTrustPanel diagnostics mode reset", () => {
  it("returns to basic mode when the message changes", () => {
    const debug = {
      latencies_ms: {},
      retrieval_count: 6,
      selected_count: 3,
      rerank_applied: false,
    } as unknown as ChatDebugResponse;
    const props = panelProps({ debug, showInterpretationDetails: true });
    const { rerender } = render(<AnswerTrustPanel {...props} />);
    fireEvent.click(screen.getByRole("tab", { name: "Technical" }));
    expect(screen.getByRole("tab", { name: "Technical" })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    rerender(<AnswerTrustPanel {...props} messageId="msg-2" />);
    expect(screen.getByRole("tab", { name: "Technical" })).toHaveAttribute(
      "aria-selected",
      "false",
    );
  });

  it("returns to basic mode when interpretation details are withdrawn", () => {
    const debug = {
      latencies_ms: {},
      retrieval_count: 6,
      selected_count: 3,
      rerank_applied: false,
    } as unknown as ChatDebugResponse;
    const props = panelProps({ debug, showInterpretationDetails: true });
    const { rerender } = render(<AnswerTrustPanel {...props} />);
    fireEvent.click(screen.getByRole("tab", { name: "Technical" }));
    rerender(<AnswerTrustPanel {...props} showInterpretationDetails={false} />);
    expect(screen.queryByText(/retrieval diagnostics/i)).toBeNull();
  });
});
