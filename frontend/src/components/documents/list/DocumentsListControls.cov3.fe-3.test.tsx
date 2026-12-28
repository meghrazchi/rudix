import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DocumentsBulkBar } from "@/components/documents/list/DocumentsBulkBar";
import { DocumentsFilterBar } from "@/components/documents/list/DocumentsFilterBar";
import { DocumentsTableFooter } from "@/components/documents/list/DocumentsTableFooter";
import {
  DocumentsPageActions,
  DocumentsSummary,
} from "@/components/documents/list/DocumentsPageActions";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { renderWithProviders } from "@/test/render";

const tp = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

const asCtl = (ctl: object) => ctl as unknown as DocumentsPageController;

const options = (...values: string[]) =>
  values.map((value) => ({ value, label: value }));

describe("DocumentsFilterBar", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      statusFilterOptions: options("all", "failed"),
      freshnessFilterOptions: options("all", "stale"),
      qualityFilterOptions: options("all", "draft"),
      sortByOptions: options("created_at", "filename"),
      fileTypeFilterOptions: options("all", "pdf"),
      statusFilter: "all",
      setStatusFilter: vi.fn(),
      freshnessFilter: "all",
      setFreshnessFilter: vi.fn(),
      qualityFilter: "all",
      setQualityFilter: vi.fn(),
      sortBy: "created_at",
      setSortBy: vi.fn(),
      sortOrder: "desc",
      setSortOrder: vi.fn(),
      setOffset: vi.fn(),
      filenameSearch: "",
      setFilenameSearch: vi.fn(),
      fileTypeFilter: "all",
      setFileTypeFilter: vi.fn(),
      documents: [{}, {}],
      totalDocumentsCount: 9,
      cursorMode: false,
      isFiltered: false,
      clearFilters: vi.fn(),
      ...overrides,
    };
  }

  it("reports the row count and forwards the search text", () => {
    const ctl = makeCtl();
    render(<DocumentsFilterBar ctl={asCtl(ctl)} />);
    expect(
      screen.getByText('showing:{"shown":2,"total":9}'),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "plan" },
    });
    expect(ctl.setFilenameSearch).toHaveBeenCalledWith("plan");
  });

  it.each([
    ["typeLabel", "pdf", "setFileTypeFilter"],
    ["statusLabel", "failed", "setStatusFilter"],
    ["freshnessLabel", "stale", "setFreshnessFilter"],
    ["qualityLabel", "draft", "setQualityFilter"],
    ["sortLabel", "filename", "setSortBy"],
    ["orderLabel", "asc", "setSortOrder"],
  ] as const)(
    "applies %s and returns to the first page",
    async (label, value, setter) => {
      const ctl = makeCtl();
      render(<DocumentsFilterBar ctl={asCtl(ctl)} />);
      if (label !== "statusLabel") {
        await userEvent.click(screen.getByRole("button", { name: "filters" }));
      }
      await userEvent.selectOptions(
        screen.getByRole("combobox", { name: new RegExp(`^${label}`) }),
        value,
      );
      expect(ctl.setOffset).toHaveBeenCalledWith(0);
      expect(ctl[setter]).toHaveBeenCalledWith(value);
    },
  );

  it("clears the filters once there are some", async () => {
    const ctl = makeCtl({ isFiltered: true });
    render(<DocumentsFilterBar ctl={asCtl(ctl)} />);
    await userEvent.click(screen.getByRole("button", { name: "clearFilters" }));
    expect(ctl.clearFilters).toHaveBeenCalledTimes(1);
  });

  it("leaves the count to the footer in a cursor-paged list", () => {
    render(<DocumentsFilterBar ctl={asCtl(makeCtl({ cursorMode: true }))} />);
    expect(screen.queryByText(/^showing/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "clearFilters" }),
    ).not.toBeInTheDocument();
  });
});

describe("DocumentsBulkBar", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      capabilities: { canDelete: true },
      setOffset: vi.fn(),
      selectedIds: new Set(["a"]),
      setDeleteModalState: vi.fn(),
      documents: [
        { document_id: "a", filename: "a.pdf" },
        { document_id: "b", filename: "b.pdf" },
      ],
      isBulkDeleting: false,
      someSelected: true,
      canGoPrevDocuments: true,
      canGoNextDocuments: true,
      currentPage: 2,
      paginationItems: [1, 2, null, 9],
      cursorMode: false,
      documentsList: {},
      ...overrides,
    };
  }

  it("asks to confirm deletion of the selected files only", async () => {
    const ctl = makeCtl();
    render(<DocumentsBulkBar ctl={asCtl(ctl)} />);
    expect(
      screen.getByText('bulkSelectedSingle:{"count":1}'),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /deleteSelected/ }),
    );
    expect(ctl.setDeleteModalState).toHaveBeenCalledWith({
      open: true,
      documentId: null,
      filenames: ["a.pdf"],
    });
  });

  it("uses the plural label and disables while bulk deleting", () => {
    render(
      <DocumentsBulkBar
        ctl={asCtl(
          makeCtl({
            selectedIds: new Set(["a", "b"]),
            isBulkDeleting: true,
          }),
        )}
      />,
    );
    expect(
      screen.getByText('bulkSelectedPlural:{"count":2}'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /deleteSelected/ }),
    ).toBeDisabled();
  });

  it("hides the bulk bar without delete rights", () => {
    render(
      <DocumentsBulkBar
        ctl={asCtl(makeCtl({ capabilities: { canDelete: false } }))}
      />,
    );
    expect(screen.queryByText(/bulkSelected/)).not.toBeInTheDocument();
  });

  it("stays away without a selection", () => {
    const { container } = render(
      <DocumentsBulkBar ctl={asCtl(makeCtl({ someSelected: false }))} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("DocumentsTableFooter", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      capabilities: { canDelete: true },
      setOffset: vi.fn(),
      selectedIds: new Set(["a"]),
      setDeleteModalState: vi.fn(),
      documents: [
        { document_id: "a", filename: "a.pdf" },
        { document_id: "b", filename: "b.pdf" },
      ],
      isBulkDeleting: false,
      someSelected: true,
      canGoPrevDocuments: true,
      canGoNextDocuments: true,
      currentPage: 2,
      paginationItems: [1, 2, null, 9],
      cursorMode: false,
      documentsList: {},
      ...overrides,
    };
  }

  it("pages by offset with previous, numbers, and next", async () => {
    const ctl = makeCtl();
    render(<DocumentsTableFooter ctl={asCtl(ctl)} />);
    expect(screen.getByText("...")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    await userEvent.click(screen.getByRole("button", { name: "previous" }));
    const previous = ctl.setOffset.mock.calls[0][0] as (n: number) => number;
    expect(previous(40)).toBe(20);
    expect(previous(5)).toBe(0);

    await userEvent.click(screen.getByRole("button", { name: "9" }));
    expect(ctl.setOffset).toHaveBeenLastCalledWith(160);

    await userEvent.click(screen.getByRole("button", { name: "next" }));
    const next = ctl.setOffset.mock.calls[2][0] as (n: number) => number;
    expect(next(20)).toBe(40);
  });

  it("is not shown for a single page", () => {
    const { container } = render(
      <DocumentsTableFooter ctl={asCtl(makeCtl({ paginationItems: [1] }))} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("DocumentsPageActions", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      setIsUploadModalOpen: vi.fn(),
      isReindexAllPending: false,
      handleReindexAllNonIndexedDocuments: vi.fn().mockResolvedValue(undefined),
      capabilities: { canUpload: true, canReindex: true },
      reindexMutation: { isPending: false },
      reindexAllEligibleCount: 3,
      isLibraryEmpty: false,
      ...overrides,
    };
  }
  const openMenu = () =>
    userEvent.click(screen.getByRole("button", { name: "moreActions" }));

  it("opens the upload dialog", async () => {
    const ctl = makeCtl();
    renderWithProviders(<DocumentsPageActions ctl={asCtl(ctl)} />);
    await userEvent.click(
      screen.getByRole("button", { name: "uploadDocument" }),
    );
    expect(ctl.setIsUploadModalOpen).toHaveBeenCalledWith(true);
  });

  it("re-indexes everything only after confirmation", async () => {
    const ctl = makeCtl();
    renderWithProviders(<DocumentsPageActions ctl={asCtl(ctl)} />);

    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: "reindexAll" }));
    expect(
      screen.getByText('reindexAllConfirmBody:{"count":3}'),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^cancel$/i }));
    await waitFor(() =>
      expect(
        screen.queryByText("reindexAllConfirmTitle"),
      ).not.toBeInTheDocument(),
    );
    expect(ctl.handleReindexAllNonIndexedDocuments).not.toHaveBeenCalled();

    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: "reindexAll" }));
    await userEvent.click(screen.getByRole("button", { name: "reindexAll" }));
    expect(ctl.handleReindexAllNonIndexedDocuments).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["queuing", { isReindexAllPending: true }, "reindexAllQueuing"],
    [
      "a running re-index",
      { reindexMutation: { isPending: true } },
      "reindexAll",
    ],
    ["nothing to do", { reindexAllEligibleCount: 0 }, "reindexAll"],
  ])("blocks re-index all while %s", async (_name, overrides, label) => {
    renderWithProviders(
      <DocumentsPageActions ctl={asCtl(makeCtl(overrides))} />,
    );
    await openMenu();
    expect(screen.getByRole("button", { name: label })).toBeDisabled();
  });

  it("offers nothing to read-only roles", () => {
    renderWithProviders(
      <DocumentsPageActions
        ctl={asCtl(
          makeCtl({ capabilities: { canUpload: false, canReindex: false } }),
        )}
      />,
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("leaves the upload button to the empty state of an empty library", () => {
    renderWithProviders(
      <DocumentsPageActions ctl={asCtl(makeCtl({ isLibraryEmpty: true }))} />,
    );
    expect(
      screen.queryByRole("button", { name: "uploadDocument" }),
    ).not.toBeInTheDocument();
  });
});

describe("DocumentsSummary", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      capabilities: { canUpload: true },
      allDocumentsStatusCount: 10,
      indexedStatusCount: 5,
      processingStatusCount: 2,
      failedStatusCount: 3,
      uploadFeedback: null,
      ...overrides,
    };
  }

  it("states the indexing counts", () => {
    render(<DocumentsSummary ctl={asCtl(makeCtl())} />);
    for (const part of [
      'fileCount:{"count":10}',
      'indexedCount:{"count":5}',
      'processingCount:{"count":2}',
      'failedCount:{"count":3}',
    ]) {
      expect(screen.getByText(part)).toBeInTheDocument();
    }
    expect(screen.queryByText("readOnlyRole")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("marks read-only roles and leaves out zero counts", () => {
    render(
      <DocumentsSummary
        ctl={asCtl(
          makeCtl({
            capabilities: { canUpload: false },
            processingStatusCount: 0,
            failedStatusCount: 0,
            uploadFeedback: { state: "queued", message: "ok" },
          }),
        )}
      />,
    );
    expect(screen.getByText("readOnlyRole")).toBeInTheDocument();
    expect(screen.queryByText(/processingCount|failedCount/)).toBeNull();
    expect(screen.getByRole("status")).not.toHaveTextContent("Trace ID");
  });

  it("shows the last upload with its trace id", () => {
    render(
      <DocumentsSummary
        ctl={asCtl(
          makeCtl({
            uploadFeedback: {
              state: "failed",
              message: "too big",
              requestId: "req-7",
            },
          }),
        )}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "lastUploadState failed. too big (Trace ID: req-7)",
    );
  });
});
