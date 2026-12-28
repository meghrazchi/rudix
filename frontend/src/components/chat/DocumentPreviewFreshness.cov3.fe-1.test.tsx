import type { ComponentProps } from "react";

import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModalContent";
import { getDocument } from "@/lib/api/documents";
import { mockDocumentDetail } from "@/test/msw/fixtures";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/lib/observability", () => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));

vi.mock("@/lib/api/documents", () => ({
  getDocument: vi.fn(),
  downloadDocumentFile: vi.fn(),
}));

type Citation = ComponentProps<
  typeof CitationPreviewDrawer
>["citations"][number];
type Doc = Awaited<ReturnType<typeof getDocument>>;

const mockedGetDocument = vi.mocked(getDocument);

function cite(overrides: Partial<Citation> = {}): Citation {
  return {
    document_id: "doc-1",
    chunk_id: "chunk-abcdefghij",
    filename: "Handbook.pdf",
    page_number: 3,
    text_snippet: "Cited passage.",
    ...overrides,
  };
}

function pendingDocument(): void {
  mockedGetDocument.mockImplementation(() => new Promise<Doc>(() => {}));
}

function renderDrawer(citations: Citation[]) {
  return renderWithProviders(
    <CitationPreviewDrawer citations={citations} onClose={vi.fn()} />,
  );
}

beforeEach(() => {
  mockedGetDocument.mockReset();
});

describe("CitationPreviewDrawer freshness derivation", () => {
  const cases: Array<[Partial<Citation>, string, string | null]> = [
    [{ doc_review_status: "needs_review" }, "unreviewed", "Not checked yet"],
    [{ doc_unreviewed_warning: true }, "unreviewed", "Not checked yet"],
    [{ doc_review_status: "stale" }, "stale", "May be out of date"],
    [{ doc_stale_warning: true }, "stale", "May be out of date"],
    [{ doc_review_status: "expired" }, "expired", "No longer valid"],
    [{ source_trust_status: "deleted" }, "expired", "No longer valid"],
    [{ source_trust_status: "expired" }, "expired", "No longer valid"],
    [{ doc_expired_warning: true }, "expired", "No longer valid"],
    [{ doc_review_status: "archived" }, "deprecated", "Replaced"],
    [{ source_trust_status: "deprecated" }, "deprecated", "Replaced"],
    [{ source_trust_status: "superseded" }, "deprecated", "Replaced"],
    [{ source_trust_status: "revoked" }, "deprecated", "Replaced"],
    [{ doc_deprecated_warning: true }, "deprecated", "Replaced"],
    [{ source_trust_status: "draft" }, "draft", "Draft"],
    [{ source_trust_status: "trusted" }, "current", "Current"],
    [{ source_trust_status: "current" }, "current", "Current"],
    [{ freshness_state: "unknown" }, "unknown", "Unknown"],
    [{ source_trust_status: "uploaded" }, "-", null],
  ];

  it.each(cases)("maps %o to %s", (overrides, _state, badge) => {
    pendingDocument();
    renderDrawer([cite(overrides)]);

    if (badge) {
      expect(screen.getAllByText(badge)[0]).toBeInTheDocument();
    } else {
      expect(screen.queryByText("Current")).not.toBeInTheDocument();
      expect(screen.queryByText("Unknown")).not.toBeInTheDocument();
    }
  });

  it("shows every quality warning that applies to the citation", () => {
    pendingDocument();
    renderDrawer([
      cite({
        doc_expired_warning: true,
        doc_deprecated_warning: true,
        table_extraction_confidence: 0.2,
        doc_extraction_warning: true,
        doc_processing_warning: true,
        doc_ocr_quality_status: "medium",
      }),
    ]);

    expect(
      screen.getByText(/This file is no longer valid/),
    ).toBeInTheDocument();
    expect(screen.getByText(/This file has been replaced/)).toBeInTheDocument();
    expect(
      screen.getByText(/table could not be read reliably/),
    ).toBeInTheDocument();
    expect(screen.getByText(/could not be read well/)).toBeInTheDocument();
    expect(screen.getByText(/read only in part/)).toBeInTheDocument();
  });

  it("warns about a file that is left out of new answers", () => {
    pendingDocument();
    renderDrawer([cite({ doc_is_excluded_status: true })]);
    expect(screen.getByText(/This file has been replaced/)).toBeInTheDocument();
  });

  it("warns about low OCR from document metadata", async () => {
    mockedGetDocument.mockResolvedValue({
      ...mockDocumentDetail,
      ocr_quality_status: "low",
    });
    renderDrawer([cite({ doc_ocr_quality_status: "not_required" })]);

    expect(
      await screen.findByText(/scan that is hard to read/),
    ).toBeInTheDocument();
  });
});
