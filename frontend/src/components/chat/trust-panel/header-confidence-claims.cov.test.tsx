import { fireEvent, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { ClaimSupportSection } from "@/components/chat/trust-panel/ClaimSupportSection";
import { ConfidenceSection } from "@/components/chat/trust-panel/ConfidenceSection";
import { TrustPanelHeader } from "@/components/chat/trust-panel/TrustPanelHeader";
import { trackFeatureEvent } from "@/lib/analytics";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn().mockResolvedValue(undefined),
}));

type HeaderProps = ComponentProps<typeof TrustPanelHeader> & {
  setDiagnosticsMode: Mock;
};

function headerProps(overrides: Record<string, unknown> = {}): HeaderProps {
  return {
    messageId: "m-1",
    hideHeader: false,
    showInterpretationDetails: true,
    diagnosticsMode: "basic" as const,
    setDiagnosticsMode: vi.fn(),
    answerModeBadgeRecord: null,
    warnings: ["w1", "w2"],
    confidenceScore: 0.8,
    trustMetadata: null,
    debug: null,
    onSaveAsKnowledgeCard: undefined,
    onReportIssue: undefined,
    ...overrides,
  } as unknown as HeaderProps;
}

describe("TrustPanelHeader", () => {
  beforeEach(() => {
    vi.mocked(trackFeatureEvent).mockClear();
  });

  it("renders only the tabs when the header is hidden", () => {
    const props = headerProps({ hideHeader: true });
    renderWithProviders(<TrustPanelHeader {...props} />);
    expect(screen.queryByText("Answer Explanation")).not.toBeInTheDocument();
    const basic = screen.getByRole("tab", { name: "Simple" });
    const expert = screen.getByRole("tab", { name: "Technical" });
    expect(basic).toHaveAttribute("aria-selected", "true");
    expect(expert).toHaveAttribute("aria-selected", "false");
    fireEvent.click(expert);
    fireEvent.click(basic);
    expect(props.setDiagnosticsMode).toHaveBeenNthCalledWith(1, "expert");
    expect(props.setDiagnosticsMode).toHaveBeenNthCalledWith(2, "basic");
  });

  it("renders nothing but the wrapper when hidden without interpretation details", () => {
    renderWithProviders(
      <TrustPanelHeader
        {...headerProps({ hideHeader: true, showInterpretationDetails: false })}
      />,
    );
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("reflects the expert mode in the hidden-header tabs", () => {
    renderWithProviders(
      <TrustPanelHeader
        {...headerProps({ hideHeader: true, diagnosticsMode: "expert" })}
      />,
    );
    expect(screen.getByRole("tab", { name: "Technical" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("renders the full header with mode badge and switches modes", () => {
    const props = headerProps({
      diagnosticsMode: "expert",
      answerModeBadgeRecord: { cls: "badge-x", icon: "bolt", label: "Guided" },
    });
    renderWithProviders(<TrustPanelHeader {...props} />);
    expect(screen.getByText("Answer Explanation")).toBeInTheDocument();
    expect(screen.getByText("Guided")).toHaveClass("badge-x");
    expect(screen.getByRole("tab", { name: "Technical" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Simple" }));
    fireEvent.click(screen.getByRole("tab", { name: "Technical" }));
    expect(props.setDiagnosticsMode).toHaveBeenNthCalledWith(1, "basic");
    expect(props.setDiagnosticsMode).toHaveBeenNthCalledWith(2, "expert");
    expect(
      screen.queryByTestId("trust-panel-save-knowledge-card-btn"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("trust-panel-report-issue-btn"),
    ).not.toBeInTheDocument();
  });

  it("hides the tabs in the full header without interpretation details", () => {
    renderWithProviders(
      <TrustPanelHeader
        {...headerProps({ showInterpretationDetails: false })}
      />,
    );
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("calls the save callback", () => {
    const onSave = vi.fn();
    renderWithProviders(
      <TrustPanelHeader {...headerProps({ onSaveAsKnowledgeCard: onSave })} />,
    );
    fireEvent.click(screen.getByTestId("trust-panel-save-knowledge-card-btn"));
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("reports an issue with the trace id from trust metadata", () => {
    const onReport = vi.fn();
    renderWithProviders(
      <TrustPanelHeader
        {...headerProps({
          onReportIssue: onReport,
          trustMetadata: {
            retrieval: { trace_request_id: "trace-tm" },
            confidence: { trust_level: "high" },
          },
          debug: { trace_request_id: "trace-debug" },
        })}
      />,
    );
    fireEvent.click(screen.getByTestId("trust-panel-report-issue-btn"));
    expect(onReport).toHaveBeenCalledWith({
      warnings: ["w1", "w2"],
      traceId: "trace-tm",
      trustScore: 0.8,
      trustLevel: "high",
    });
    expect(trackFeatureEvent).toHaveBeenCalledWith(
      "feature.chat.trust_panel_feedback_submitted",
      expect.objectContaining({ entityId: "m-1", count: 2 }),
    );
  });

  it("falls back to the debug trace id, then to null", () => {
    const onReport = vi.fn();
    const { rerender } = renderWithProviders(
      <TrustPanelHeader
        {...headerProps({
          onReportIssue: onReport,
          debug: { trace_request_id: "trace-debug" },
        })}
      />,
    );
    fireEvent.click(screen.getByTestId("trust-panel-report-issue-btn"));
    expect(onReport).toHaveBeenLastCalledWith(
      expect.objectContaining({ traceId: "trace-debug", trustLevel: null }),
    );
    rerender(
      <TrustPanelHeader {...headerProps({ onReportIssue: onReport })} />,
    );
    fireEvent.click(screen.getByTestId("trust-panel-report-issue-btn"));
    expect(onReport).toHaveBeenLastCalledWith(
      expect.objectContaining({ traceId: null }),
    );
  });
});

function explanation(overrides: Record<string, unknown> = {}) {
  return {
    top_similarity: 0.9,
    average_similarity: 0.8,
    top_rerank_score: 0.7,
    citation_coverage_score: 0.6,
    citation_support_score: 0.5,
    retrieval_agreement_score: 0.4,
    ...overrides,
  } as never;
}

describe("ConfidenceSection", () => {
  it("renders the category badge and bar when there is no trust metadata", () => {
    renderWithProviders(
      <ConfidenceSection
        confidenceScore={0.5}
        confidenceCategory="medium"
        confidenceExplanation={null}
        trustMetadata={null}
      />,
    );
    expect(screen.getByText("Trust Score")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Confidence score" });
    expect(bar).toHaveAttribute("aria-valuenow", "50");
    expect(bar).toHaveStyle({ width: "50%" });
    expect(bar.className).toContain("bg-app-warning");
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("medium")).toBeInTheDocument();
    expect(screen.queryByTestId("trust-level-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("confidence-reasons")).not.toBeInTheDocument();
    expect(screen.queryByText("Top similarity")).not.toBeInTheDocument();
  });

  it("shows the trust level badge, reasons and every multiplier", () => {
    renderWithProviders(
      <ConfidenceSection
        confidenceScore={0.9}
        confidenceCategory="high"
        confidenceExplanation={explanation()}
        trustMetadata={
          {
            confidence: {
              trust_level: "high",
              reasons: [
                { code: "a", impact: "positive", label: "Good sources" },
                { code: "b", impact: "negative", label: "Old sources" },
                { code: "c", impact: "neutral", label: "Neutral note" },
              ],
              freshness_multiplier: 0.9,
              ocr_quality_multiplier: 0.8,
              conflict_multiplier: 0.7,
              table_quality_multiplier: 0.65,
              extraction_quality_multiplier: 0.5,
              graph_evidence_boost: 0.1,
            },
          } as never
        }
      />,
    );
    expect(screen.getByTestId("trust-level-badge")).toHaveTextContent("High");
    expect(screen.getByTestId("confidence-reasons")).toBeInTheDocument();
    expect(screen.getByText("Good sources")).toBeInTheDocument();
    expect(screen.getByText("Old sources")).toBeInTheDocument();
    expect(screen.getByText("Neutral note")).toBeInTheDocument();
    expect(screen.getByText("Top similarity")).toBeInTheDocument();
    expect(screen.getByText("0.900")).toBeInTheDocument();
    expect(screen.getByText("60.0%")).toBeInTheDocument();
    expect(screen.getByText("Freshness factor")).toBeInTheDocument();
    expect(screen.getByText("OCR quality factor")).toBeInTheDocument();
    expect(screen.getByText("Conflict factor")).toBeInTheDocument();
    expect(screen.getByText("Table quality factor")).toBeInTheDocument();
    expect(screen.getByText("Extraction quality factor")).toBeInTheDocument();
    expect(screen.getByText("+10.0%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar").className).toContain(
      "bg-app-success",
    );
  });

  it("hides neutral multipliers and an empty reason list", () => {
    renderWithProviders(
      <ConfidenceSection
        confidenceScore={0.2}
        confidenceCategory="low"
        confidenceExplanation={explanation()}
        trustMetadata={
          {
            confidence: {
              trust_level: null,
              reasons: [],
              freshness_multiplier: 1.0,
              ocr_quality_multiplier: null,
              conflict_multiplier: 1.0,
              table_quality_multiplier: 1.0,
              extraction_quality_multiplier: 1.0,
              graph_evidence_boost: 0,
            },
          } as never
        }
      />,
    );
    expect(screen.getByText("low")).toBeInTheDocument();
    expect(screen.getByRole("progressbar").className).toContain(
      "bg-app-danger",
    );
    expect(screen.queryByTestId("confidence-reasons")).not.toBeInTheDocument();
    for (const label of [
      "Freshness factor",
      "OCR quality factor",
      "Conflict factor",
      "Table quality factor",
      "Extraction quality factor",
      "Graph boost",
    ]) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
  });
});

describe("ClaimSupportSection", () => {
  const verification = (overrides: Record<string, unknown> = {}) =>
    ({
      claim_count: 2,
      supported_count: 1,
      partially_supported_count: 1,
      unsupported_count: 0,
      unverifiable_count: 0,
      aggregate_support_score: 0.75,
      score: 0.5,
      claims: [],
      ...overrides,
    }) as never;

  it("renders nothing for null or zero claims", () => {
    const a = renderWithProviders(
      <ClaimSupportSection
        groundedVerification={null}
        trustCitations={[]}
        onOpenCitation={vi.fn()}
      />,
    );
    expect(a.container).toBeEmptyDOMElement();
    const b = renderWithProviders(
      <ClaimSupportSection
        groundedVerification={verification({ claim_count: 0 })}
        trustCitations={[]}
        onOpenCitation={vi.fn()}
      />,
    );
    expect(b.container).toBeEmptyDOMElement();
  });

  it("explains when claim-level mapping is unavailable", () => {
    renderWithProviders(
      <ClaimSupportSection
        groundedVerification={verification()}
        trustCitations={[]}
        onOpenCitation={vi.fn()}
      />,
    );
    expect(screen.getByText("Claim Support (1/2)")).toBeInTheDocument();
    expect(screen.getByText("Aggregate support")).toBeInTheDocument();
    expect(screen.getByText("75.0%")).toBeInTheDocument();
    expect(
      screen.getByText(/Claim-level citation mapping is not available/),
    ).toBeInTheDocument();
  });

  it("maps claims to citations, skips unknown indices and opens a citation", () => {
    const onOpen = vi.fn();
    const citations = [
      { document_id: "d1", chunk_id: "c1", filename: "a.pdf", page_number: 3 },
      {
        document_id: "d2",
        chunk_id: "c2",
        filename: "b.pdf",
        source_title: "Book B",
        page_number: null,
      },
      { document_id: "d3", chunk_id: "c3", filename: null },
    ] as never;
    renderWithProviders(
      <ClaimSupportSection
        groundedVerification={verification({
          claims: [
            {
              claim_index: 1,
              claim_text: "Claim one",
              support_status: "supported",
              support_score: 0.9,
              citation_indices: [1, 2, 3, 9],
            },
            {
              claim_index: 2,
              claim_text: "Claim two",
              support_status: "unsupported",
              support_score: 0.1,
              citation_indices: [8],
            },
          ],
        })}
        trustCitations={citations}
        onOpenCitation={onOpen}
      />,
    );
    expect(screen.getByText("Claim one")).toBeInTheDocument();
    expect(screen.getByText("Support 90.0%")).toBeInTheDocument();
    expect(screen.getByText("Claim 2")).toBeInTheDocument();
    expect(
      screen.getByText("No validated citations mapped to this claim."),
    ).toBeInTheDocument();
    const first = screen.getByRole("button", {
      name: "Preview source 1 for claim 1",
    });
    expect(first).toHaveTextContent("Source 1 · p. 3");
    expect(first).toHaveAttribute("title", "a.pdf");
    expect(
      screen.getByRole("button", { name: "Preview source 2 for claim 1" }),
    ).toHaveAttribute("title", "Book B");
    expect(
      screen.getByRole("button", { name: "Preview source 3 for claim 1" }),
    ).toHaveAttribute("title", "Source");
    fireEvent.click(first);
    expect(onOpen).toHaveBeenCalledWith(citations[0]);
  });
});
