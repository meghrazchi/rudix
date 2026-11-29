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

function field(label: string): string | null | undefined {
  return screen.getByText(label, { selector: "p" }).nextElementSibling
    ?.textContent;
}

beforeEach(() => {
  mockedGetDocument.mockReset();
});

describe("CitationPreviewDrawer freshness derivation", () => {
  const cases: Array<[Partial<Citation>, string, string | null]> = [
    [{ doc_review_status: "needs_review" }, "unreviewed", "Unreviewed"],
    [{ doc_unreviewed_warning: true }, "unreviewed", "Unreviewed"],
    [{ doc_review_status: "stale" }, "stale", "Stale"],
    [{ doc_stale_warning: true }, "stale", "Stale"],
    [{ doc_review_status: "expired" }, "expired", "Expired"],
    [{ source_trust_status: "deleted" }, "expired", "Expired"],
    [{ source_trust_status: "expired" }, "expired", "Expired"],
    [{ doc_expired_warning: true }, "expired", "Expired"],
    [{ doc_review_status: "archived" }, "deprecated", "Deprecated"],
    [{ source_trust_status: "deprecated" }, "deprecated", "Deprecated"],
    [{ source_trust_status: "superseded" }, "deprecated", "Deprecated"],
    [{ source_trust_status: "revoked" }, "deprecated", "Deprecated"],
    [{ doc_deprecated_warning: true }, "deprecated", "Deprecated"],
    [{ source_trust_status: "draft" }, "draft", "Draft"],
    [{ source_trust_status: "trusted" }, "current", "Current"],
    [{ source_trust_status: "current" }, "current", "Current"],
    [{ freshness_state: "unknown" }, "unknown", "Unknown"],
    [{ source_trust_status: "uploaded" }, "-", null],
  ];

  it.each(cases)("maps %o to %s", (overrides, state, badge) => {
    pendingDocument();
    renderDrawer([cite(overrides)]);

    expect(field("Freshness")).toBe(state);
    if (badge) {
      expect(screen.getByText(badge)).toBeInTheDocument();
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

    expect(screen.getByText(/This source is expired/)).toBeInTheDocument();
    expect(
      screen.getByText(/This source is deprecated or superseded/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/low-confidence table extraction/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/had extraction quality issues/),
    ).toBeInTheDocument();
    expect(screen.getByText(/only partially processed/)).toBeInTheDocument();
    expect(screen.getByText("OCR medium")).toBeInTheDocument();
  });

  it("warns about low OCR from document metadata and hides not_required", async () => {
    mockedGetDocument.mockResolvedValue({
      ...mockDocumentDetail,
      ocr_quality_status: "low",
    });
    renderDrawer([cite({ doc_ocr_quality_status: "not_required" })]);

    expect(await screen.findByText(/low-confidence OCR/)).toBeInTheDocument();
    expect(screen.queryByText("OCR not_required")).not.toBeInTheDocument();
  });
});
