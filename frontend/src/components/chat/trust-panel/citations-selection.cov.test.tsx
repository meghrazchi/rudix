import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CitationsSection } from "@/components/chat/trust-panel/CitationsSection";
import { SourceSelectionSection } from "@/components/chat/trust-panel/SourceSelectionSection";
import {
  StatRow,
  WarningBanner,
} from "@/components/chat/trust-panel/TrustPrimitives";
import { trackFeatureEvent } from "@/lib/analytics";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn().mockResolvedValue(undefined),
}));

describe("CitationsSection", () => {
  it("renders nothing without citations", () => {
    const { container } = renderWithProviders(
      <CitationsSection
        trustCitations={[]}
        messageId="m1"
        onOpenCitation={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders a minimal citation with the unknown-document title", () => {
    renderWithProviders(
      <CitationsSection
        trustCitations={[{ document_id: "d", chunk_id: "c" } as never]}
        messageId="m1"
        onOpenCitation={vi.fn()}
      />,
    );
    expect(screen.getByText("Sources (1)")).toBeInTheDocument();
    expect(screen.getByText("Unknown document")).toBeInTheDocument();
    expect(screen.queryByText(/^Score/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Updated/)).not.toBeInTheDocument();
  });

  it("renders a rich citation with every badge, dates and scores", () => {
    const onOpen = vi.fn();
    const citation = {
      document_id: "d1",
      chunk_id: "c1",
      source_title: "Handbook",
      filename: "handbook.pdf",
      page_number: 4,
      source_trust_status: "trusted",
      freshness_state: "stale",
      doc_ocr_quality_status: "low",
      table_low_confidence_warning: true,
      doc_extraction_quality: "encrypted",
      doc_extraction_warning: true,
      doc_processing_warning: true,
      conflict_status: "conflicting",
      doc_version_label: "2.1",
      doc_last_updated_at: "2026-06-18T10:00:00Z",
      source_last_synced_at: "2026-06-19T10:00:00Z",
      score: 0.5,
      rerank_score: 0.25,
      is_table_chunk: true,
    } as never;
    const { container } = renderWithProviders(
      <CitationsSection
        trustCitations={[citation]}
        messageId="msg-9"
        onOpenCitation={onOpen}
      />,
    );
    expect(screen.getByText("Handbook")).toBeInTheDocument();
    expect(screen.getByText("v2.1")).toBeInTheDocument();
    expect(screen.getByText("p. 4")).toBeInTheDocument();
    expect(screen.getByTestId("freshness-state-badge")).toBeInTheDocument();
    expect(
      screen.getByTestId("table-low-confidence-badge"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("extraction-warning-badge")).toHaveTextContent(
      "Encrypted",
    );
    expect(screen.getByTestId("processing-warning-badge")).toBeInTheDocument();
    expect(screen.getByText(/Updated/)).toHaveTextContent(/Synced/);
    expect(screen.getByText(/Score 0\.500/)).toHaveTextContent(
      "Score 0.500 · Rerank 0.250 · Table",
    );
    expect(
      container.querySelector("[data-freshness-state='stale']"),
    ).not.toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Preview Handbook" }));
    expect(onOpen).toHaveBeenCalledWith(citation);
    expect(trackFeatureEvent).toHaveBeenCalledWith(
      "feature.chat.trust_panel_citation_clicked",
      expect.objectContaining({ entityId: "msg-9", source: "trust_panel" }),
    );
  });

  it("falls back to filename, section and a single date", () => {
    renderWithProviders(
      <CitationsSection
        trustCitations={[
          {
            document_id: "d2",
            chunk_id: "c2",
            filename: "notes.txt",
            source_section: "Section B",
            doc_last_updated_at: "2026-06-18T10:00:00Z",
            score: 0.1,
          } as never,
          {
            document_id: "d3",
            chunk_id: "c3",
            source_title: "Second doc",
            source_last_synced_at: "2026-06-19T10:00:00Z",
          } as never,
        ]}
        messageId="m"
        onOpenCitation={vi.fn()}
      />,
    );
    expect(screen.getByText("notes.txt")).toBeInTheDocument();
    expect(screen.getByText("Section B")).toBeInTheDocument();
    expect(screen.getByText(/^Updated/)).not.toHaveTextContent("Synced");
    expect(screen.getByText(/^Synced/)).not.toHaveTextContent("Updated");
    expect(screen.getByText("Score 0.100")).toBeInTheDocument();
  });
});

describe("StatRow", () => {
  it("renders nothing for empty values and a subtle label when asked", () => {
    for (const value of [null, undefined, ""]) {
      const { container, unmount } = renderWithProviders(
        <StatRow label="L" value={value} />,
      );
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
    renderWithProviders(<StatRow label="Label" value={0} subtle />);
    expect(screen.getByText("Label").className).toContain("app-ink-subtle");
    expect(screen.getByText("0")).toBeInTheDocument();
    renderWithProviders(<StatRow label="Plain" value="v" />);
    expect(screen.getByText("Plain").className).toContain("app-ink-muted");
  });
});

describe("WarningBanner", () => {
  it("uses the warning tone by default and the info tone when neutral", () => {
    const { container, rerender } = renderWithProviders(
      <WarningBanner>careful</WarningBanner>,
    );
    expect(screen.getByText("warning")).toBeInTheDocument();
    expect(container.firstElementChild?.className).toContain("app-warning");
    rerender(<WarningBanner tone="neutral">fyi</WarningBanner>);
    expect(screen.getByText("info")).toBeInTheDocument();
    expect(container.firstElementChild?.className).toContain("bg-app-surface");
  });
});

describe("SourceSelectionSection", () => {
  it("renders nothing without a retrieval summary", () => {
    const { container } = renderWithProviders(
      <SourceSelectionSection
        retrievalSummary={null}
        retrievalDiagnostics={null}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows only the summary and rerank-off pill with no diagnostics", () => {
    renderWithProviders(
      <SourceSelectionSection
        retrievalSummary="3 candidates"
        retrievalDiagnostics={null}
      />,
    );
    expect(screen.getByText("Source selection")).toBeInTheDocument();
    expect(screen.getByText("3 candidates")).toBeInTheDocument();
    expect(screen.getByText("Rerank off")).toBeInTheDocument();
    expect(screen.queryByText(/^Request/)).not.toBeInTheDocument();
  });

  it("shows request, trace, mode and rerank fallback pills", () => {
    renderWithProviders(
      <SourceSelectionSection
        retrievalSummary="summary"
        retrievalDiagnostics={
          {
            request_id: "req-1",
            trace_request_id: "trace-1",
            search_mode: "hybrid",
            rerank_fallback_used: true,
            rerank_applied: true,
          } as never
        }
      />,
    );
    expect(screen.getByText("Request req-1")).toBeInTheDocument();
    expect(screen.getByText("Trace trace-1")).toBeInTheDocument();
    expect(screen.getByText("Mode hybrid")).toBeInTheDocument();
    expect(screen.getByText("Rerank fallback")).toBeInTheDocument();
    expect(screen.queryByText("Rerank on")).not.toBeInTheDocument();
  });

  it("hides a trace id equal to the request id and shows rerank on", () => {
    renderWithProviders(
      <SourceSelectionSection
        retrievalSummary="summary"
        retrievalDiagnostics={
          {
            request_id: "same",
            trace_request_id: "same",
            rerank_applied: true,
          } as never
        }
      />,
    );
    expect(screen.getByText("Request same")).toBeInTheDocument();
    expect(screen.queryByText(/^Trace/)).not.toBeInTheDocument();
    expect(screen.getByText("Rerank on")).toBeInTheDocument();
  });

  it("shows a trace id when no request id exists", () => {
    renderWithProviders(
      <SourceSelectionSection
        retrievalSummary="summary"
        retrievalDiagnostics={{ trace_request_id: "only-trace" } as never}
      />,
    );
    expect(screen.getByText("Trace only-trace")).toBeInTheDocument();
  });
});
