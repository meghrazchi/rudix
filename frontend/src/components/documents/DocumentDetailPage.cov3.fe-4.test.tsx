import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentDetailPage } from "@/components/documents/DocumentDetailPage";

const hook = vi.hoisted(() => ({ ctl: {} as Record<string, unknown> }));

vi.mock("@/components/documents/detail/useDocumentDetail", () => ({
  useDocumentDetail: () => hook.ctl,
}));
vi.mock("@/components/documents/detail/CitationEvidenceCallout", () => ({
  CitationEvidenceCallout: () => null,
}));
vi.mock("@/components/documents/detail/DocumentDetailTabs", () => ({
  DocumentDetailTabs: () => null,
}));
vi.mock("@/components/documents/detail/DocumentHeaderCard", () => ({
  DocumentHeaderCard: () => null,
}));
vi.mock("@/components/documents/detail/DocumentLifecycleTimeline", () => ({
  DocumentLifecycleTimeline: () => null,
}));
vi.mock("@/components/documents/detail/OriginalPreviewCard", () => ({
  OriginalPreviewCard: () => null,
}));
vi.mock("@/components/documents/detail/QualityWorkflowCard", () => ({
  QualityWorkflowCard: () => null,
}));
vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: ({
    initialIndex,
    onClose,
  }: {
    initialIndex: number;
    onClose: () => void;
  }) => (
    <button type="button" onClick={onClose}>
      {`close-preview-${initialIndex}`}
    </button>
  ),
}));

function makeCtl(overrides: Record<string, unknown> = {}) {
  return {
    td: (key: string) => key,
    detailQuery: {
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    },
    statusQuery: { refetch: vi.fn() },
    notFoundOrInaccessible: false,
    actionFeedback: null,
    actionRequestId: null,
    detail: undefined,
    currentStatus: null,
    lifecycle: [],
    previewCitationSet: null,
    setPreviewCitationSet: vi.fn(),
    ...overrides,
  };
}

const loaded = { detail: { document_id: "doc-1" }, currentStatus: "indexed" };

describe("DocumentDetailPage shell", () => {
  it("retries both the detail and status queries after a load error", () => {
    const ctl = makeCtl({
      detailQuery: {
        isLoading: false,
        isError: true,
        error: new Error("Detail unavailable"),
        refetch: vi.fn(),
      },
    });
    hook.ctl = ctl;
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByText("Detail unavailable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(ctl.detailQuery.refetch).toHaveBeenCalledTimes(1);
    expect(ctl.statusQuery.refetch).toHaveBeenCalledTimes(1);
  });

  it("appends the trace id to action feedback when there is one", () => {
    hook.ctl = makeCtl({
      ...loaded,
      actionFeedback: "Re-index queued",
      actionRequestId: "req-42",
    });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByRole("status")).toHaveTextContent(
      "Re-index queued (traceId: req-42)",
    );
  });

  it("shows action feedback without a trace suffix", () => {
    hook.ctl = makeCtl({ ...loaded, actionFeedback: "Copied" });
    render(<DocumentDetailPage documentId="doc-1" />);

    expect(screen.getByRole("status").textContent).toBe("Copied");
  });

  it("clears the citation preview when the drawer closes", () => {
    const ctl = makeCtl({
      previewCitationSet: { citations: [], initialIndex: 2 },
    });
    hook.ctl = ctl;
    render(<DocumentDetailPage documentId="doc-1" />);

    fireEvent.click(screen.getByRole("button", { name: "close-preview-2" }));

    expect(ctl.setPreviewCitationSet).toHaveBeenCalledWith(null);
  });
});
