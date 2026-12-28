import type { ComponentProps } from "react";

import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModalContent";
import { trackFeatureEvent } from "@/lib/analytics";
import { getDocument } from "@/lib/api/documents";
import { mockDocumentDetail } from "@/test/msw/fixtures";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/analytics", () => ({
  trackFeatureEvent: vi.fn(),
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
const mockedTrack = vi.mocked(trackFeatureEvent);

beforeEach(() => {
  mockedTrack.mockReset();
  mockedTrack.mockResolvedValue(undefined as never);
  mockedGetDocument.mockReset();
});

describe("CitationPreviewDrawer malformed and partial data", () => {
  it("does not request a document when the server omits its id", () => {
    renderWithProviders(
      <CitationPreviewDrawer
        citations={[
          {
            document_id: null,
            chunk_id: null,
          } as unknown as Citation,
        ]}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByText("This source cannot be shown")).toBeInTheDocument();
    expect(mockedGetDocument).not.toHaveBeenCalled();
  });

  it("offers no source link when access is allowed but no URL exists", async () => {
    mockedGetDocument.mockResolvedValue({
      ...mockDocumentDetail,
      document_type: null,
      file_type: "pdf",
      source_link_allowed: true,
      source_url: null,
    } as unknown as Doc);
    renderWithProviders(
      <CitationPreviewDrawer
        citations={[{ document_id: "doc-1", chunk_id: "chunk-1" }]}
        onClose={vi.fn()}
      />,
    );

    expect((await screen.findAllByText("PDF")).length).toBeGreaterThan(0);
    expect(
      screen.queryByRole("link", { name: /open original of/i }),
    ).not.toBeInTheDocument();
  });
});
