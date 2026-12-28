import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SelectedDocumentPanel } from "@/components/documents/list/SelectedDocumentPanel";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders as render } from "@/test/render";

const tp = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

const idle = {
  isLoading: false,
  isError: false,
  isFetching: false,
  error: null,
};

const detail = {
  document_id: "d1",
  filename: "report.pdf",
  file_type: "pdf",
  status: "indexed",
  created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
  review_status: "current",
  page_count: 4,
  chunk_count: 12,
  checksum: "abc123",
  error_message: null,
};

const chunk = {
  chunk_id: "c1",
  chunk_index: 0,
  page_number: 2,
  token_count: 40,
  text_preview: "first chunk text",
};

function renderPanel(overrides: Record<string, unknown> = {}) {
  const ctl = {
    statusFilterOptions: [{ value: "indexed", label: "Indexed" }],
    freshnessFilterOptions: [
      { value: "current", label: "Current" },
      { value: "stale", label: "Stale" },
    ],
    tp,
    selectedDocumentId: "d1",
    currentListHref: "/documents",
    isInspectOpen: true,
    setIsInspectOpen: vi.fn(),
    setChunksOffset: vi.fn(),
    detailQuery: idle,
    statusQuery: idle,
    chunksQuery: idle,
    selectedDetail: detail,
    selectedStatus: undefined,
    selectedChunks: undefined,
    detailForbidden: false,
    canGoPrevChunks: false,
    canGoNextChunks: false,
    ...overrides,
  };
  const view = render(
    <SelectedDocumentPanel ctl={ctl as unknown as DocumentsPageController} />,
  );
  return { ctl, ...view };
}

const failed = (error: unknown) => ({ ...idle, isError: true, error });

describe("SelectedDocumentPanel", () => {
  it("renders nothing without a selected document", () => {
    renderPanel({ selectedDocumentId: null });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the panel", async () => {
    const { ctl } = renderPanel();
    await userEvent.click(screen.getByRole("button", { name: /close/i }));
    expect(ctl.setIsInspectOpen).toHaveBeenCalledWith(false);
    expect(screen.getByRole("link", { name: "viewDetail" })).toHaveAttribute(
      "href",
      "/documents/d1?back=%2Fdocuments",
    );
  });

  it("shows the detail loading state", () => {
    renderPanel({
      selectedDetail: undefined,
      detailQuery: { ...idle, isLoading: true },
    });
    expect(screen.getByText("loadingDetails")).toBeInTheDocument();
    expect(screen.queryByText("chunkPreviews")).not.toBeInTheDocument();
  });

  it.each([
    ["detail", "detailQuery"],
    ["status", "statusQuery"],
  ])("shows access denied for a forbidden %s request", (_name, key) => {
    renderPanel({
      selectedDetail: undefined,
      detailForbidden: true,
      [key]: failed(
        normalizeApiError({
          status: 403,
          payload: null,
          requestId: "req-403",
        }),
      ),
    });
    expect(screen.getByText("detailAccessDenied")).toBeInTheDocument();
    expect(screen.getByText(/req-403/)).toBeInTheDocument();
  });

  it("shows a generic error for a failed detail request", async () => {
    const refetch = vi.fn();
    renderPanel({
      selectedDetail: undefined,
      detailQuery: { ...failed(new Error("detail exploded")), refetch },
    });
    expect(screen.getByText("detail exploded")).toBeInTheDocument();
    expect(screen.queryByText("detailAccessDenied")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("warns about a stale document with its translated label", () => {
    renderPanel({
      selectedDetail: {
        ...detail,
        review_status: "stale",
        error_message: "extraction partly failed",
      },
    });
    expect(
      screen.getByText('freshnessWarning:{"status":"Stale"}'),
    ).toBeInTheDocument();
    expect(screen.getByText("extraction partly failed")).toBeInTheDocument();
  });

  it("falls back to the raw review status and status value", () => {
    renderPanel({
      selectedDetail: {
        ...detail,
        review_status: "expired",
        page_count: null,
        checksum: null,
      },
      selectedStatus: { status: "processing" },
    });
    expect(
      screen.getByText('freshnessWarning:{"status":"expired"}'),
    ).toBeInTheDocument();
    expect(screen.getByText("expired")).toBeInTheDocument();
    expect(screen.getAllByText("-")).toHaveLength(2);
    // the live status wins over the stored one
    expect(screen.getByText("processing")).toBeInTheDocument();
    expect(screen.queryByText("Indexed")).not.toBeInTheDocument();
  });

  it("treats a missing review status as current", () => {
    renderPanel({ selectedDetail: { ...detail, review_status: undefined } });
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.queryByText(/freshnessWarning/)).not.toBeInTheDocument();
  });

  it("shows chunk refresh, loading, and error states", () => {
    renderPanel({
      chunksQuery: {
        isFetching: true,
        isLoading: true,
        isError: true,
        error: new Error("chunks exploded"),
      },
    });
    expect(screen.getByText("refreshing")).toBeInTheDocument();
    expect(screen.getByText("loadingChunks")).toBeInTheDocument();
    expect(screen.getByText("chunks exploded")).toBeInTheDocument();
  });

  it("shows the empty chunk state", () => {
    renderPanel({ selectedChunks: { items: [], total: 0 } });
    expect(screen.getByText("noChunksYet")).toBeInTheDocument();
  });

  it("lists chunks and pages backwards and forwards", async () => {
    const setChunksOffset = vi.fn();
    renderPanel({
      selectedChunks: {
        items: [
          chunk,
          { ...chunk, chunk_id: "c2", chunk_index: 1, page_number: null },
        ],
        total: 30,
      },
      setChunksOffset,
      canGoPrevChunks: true,
      canGoNextChunks: true,
    });
    expect(screen.getByText('chunkPage:{"n":2}')).toBeInTheDocument();
    expect(screen.getByText('chunkPage:{"n":"-"}')).toBeInTheDocument();
    expect(
      screen.getByText('showingChunks:{"shown":2,"total":30}'),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "previous" }));
    const previous = setChunksOffset.mock.calls[0][0] as (n: number) => number;
    expect(previous(16)).toBe(8);
    expect(previous(3)).toBe(0);

    await userEvent.click(screen.getByRole("button", { name: "next" }));
    const next = setChunksOffset.mock.calls[1][0] as (n: number) => number;
    expect(next(8)).toBe(16);
  });
});
