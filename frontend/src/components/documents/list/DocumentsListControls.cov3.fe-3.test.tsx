import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DocumentsFilterBar } from "@/components/documents/list/DocumentsFilterBar";
import { DocumentsTableFooter } from "@/components/documents/list/DocumentsTableFooter";
import { DocumentsUploadOverview } from "@/components/documents/list/DocumentsUploadOverview";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";

const tp = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

const asCtl = (ctl: object) => ctl as unknown as DocumentsPageController;

const options = (...values: string[]) =>
  values.map((value) => ({ value, label: value }));

describe("DocumentsFilterBar", () => {
  function makeCtl() {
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
      await userEvent.selectOptions(
        screen.getByRole("combobox", { name: new RegExp(`^${label}`) }),
        value,
      );
      expect(ctl.setOffset).toHaveBeenCalledWith(0);
      expect(ctl[setter]).toHaveBeenCalledWith(value);
    },
  );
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

  it("asks to confirm deletion of the selected files only", async () => {
    const ctl = makeCtl();
    render(<DocumentsTableFooter ctl={asCtl(ctl)} />);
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
      <DocumentsTableFooter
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
      <DocumentsTableFooter
        ctl={asCtl(makeCtl({ capabilities: { canDelete: false } }))}
      />,
    );
    expect(screen.queryByText(/bulkSelected/)).not.toBeInTheDocument();
  });

  it("pages by offset with previous, numbers, and next", async () => {
    const ctl = makeCtl();
    render(<DocumentsTableFooter ctl={asCtl(ctl)} />);
    expect(screen.getByText("...")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2" })).toHaveClass(
      "bg-[#3525cd]",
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
});

describe("DocumentsUploadOverview", () => {
  function makeCtl(overrides: Record<string, unknown> = {}) {
    return {
      tp,
      setIsUploadModalOpen: vi.fn(),
      uploadFeedback: null,
      isPageDropActive: false,
      handlePageUploadDragOver: vi.fn(),
      handlePageUploadDragLeave: vi.fn(),
      handlePageUploadDrop: vi.fn().mockResolvedValue(undefined),
      isReindexAllPending: false,
      handleReindexAllNonIndexedDocuments: vi.fn().mockResolvedValue(undefined),
      capabilities: { canUpload: true, canReindex: true },
      reindexMutation: { isPending: false },
      allDocumentsStatusCount: 10,
      indexedStatusCount: 5,
      processingStatusCount: 2,
      failedStatusCount: 3,
      reindexAllEligibleCount: 3,
      indexedUsagePercent: 50,
      ...overrides,
    };
  }

  it("opens the modal, forwards drag events, and queues a reindex", async () => {
    const ctl = makeCtl();
    render(<DocumentsUploadOverview ctl={asCtl(ctl)} />);
    const zone = screen.getByRole("button", { name: /uploadTitle/ });

    await userEvent.click(zone);
    expect(ctl.setIsUploadModalOpen).toHaveBeenCalledWith(true);
    fireEvent.dragOver(zone);
    fireEvent.dragLeave(zone);
    fireEvent.drop(zone);
    expect(ctl.handlePageUploadDragOver).toHaveBeenCalledTimes(1);
    expect(ctl.handlePageUploadDragLeave).toHaveBeenCalledTimes(1);
    expect(ctl.handlePageUploadDrop).toHaveBeenCalledTimes(1);
    expect(screen.getByText("cloud_upload")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "reindexAll" }));
    expect(ctl.handleReindexAllNonIndexedDocuments).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("highlights an active drop and shows upload feedback with a trace id", () => {
    render(
      <DocumentsUploadOverview
        ctl={asCtl(
          makeCtl({
            isPageDropActive: true,
            isReindexAllPending: true,
            uploadFeedback: {
              state: "failed",
              message: "too big",
              requestId: "req-7",
            },
          }),
        )}
      />,
    );
    expect(screen.getByText("upload_file")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "reindexAllQueuing" }),
    ).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent(
      "lastUploadState failed — too big (Trace ID: req-7)",
    );
  });

  it("marks read-only roles and omits a missing trace id", () => {
    render(
      <DocumentsUploadOverview
        ctl={asCtl(
          makeCtl({
            capabilities: { canUpload: false, canReindex: false },
            uploadFeedback: { state: "queued", message: "ok" },
          }),
        )}
      />,
    );
    expect(screen.getByText("readOnlyRole")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /uploadTitle/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: "reindexAll" })).toBeDisabled();
    expect(screen.getByRole("status")).not.toHaveTextContent("Trace ID");
  });
});
