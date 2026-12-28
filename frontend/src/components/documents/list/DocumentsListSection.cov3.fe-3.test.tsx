import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentsListSection } from "@/components/documents/list/DocumentsListSection";
import { DocumentsVirtualRows } from "@/components/documents/list/DocumentsVirtualRows";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import type { DocumentListItemResponse } from "@/lib/api/documents";
import { normalizeApiError } from "@/lib/api/errors";

const virtual = vi.hoisted(() => ({
  items: [] as Array<{ index: number; start: number; end: number }>,
  total: 0,
  keys: [] as unknown[],
}));

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (options: { getItemKey: (index: number) => unknown }) => {
    virtual.keys = [options.getItemKey(0), options.getItemKey(5)];
    return {
      getVirtualItems: () => virtual.items,
      getTotalSize: () => virtual.total,
      measureElement: () => {},
    };
  },
}));

vi.mock("@/components/documents/list/DocumentsFilterBar", () => ({
  DocumentsFilterBar: () => <div data-testid="filters" />,
}));
vi.mock("@/components/documents/list/DocumentsBulkBar", () => ({
  DocumentsBulkBar: () => null,
}));
vi.mock("@/components/documents/list/DocumentsTable", () => ({
  DocumentsTable: () => <div data-testid="table" />,
}));
vi.mock("@/components/documents/list/DocumentsTableFooter", () => ({
  DocumentsTableFooter: () => null,
}));
vi.mock("@/components/documents/list/DocumentsTableRow", () => ({
  DocumentsTableRow: ({
    document,
    ariaRowIndex,
  }: {
    document: { filename: string };
    ariaRowIndex?: number;
  }) => (
    <tr aria-rowindex={ariaRowIndex}>
      <td>{document.filename}</td>
    </tr>
  ),
}));
const tp = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

function renderSection(overrides: Record<string, unknown> = {}) {
  const ctl = {
    setIsUploadModalOpen: vi.fn(),
    tp,
    capabilities: { canUpload: true },
    actionFeedback: null,
    actionRequestId: null,
    clearFilters: vi.fn(),
    isLibraryEmpty: false,
    debouncedFilenameSearch: "",
    documentsQuery: {
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    },
    documents: [],
    listForbidden: false,
    ...overrides,
  };
  render(
    <DocumentsListSection ctl={ctl as unknown as DocumentsPageController} />,
  );
  return ctl;
}

const failedQuery = (error: unknown) => ({
  isLoading: false,
  isError: true,
  error,
  refetch: vi.fn(),
});

describe("DocumentsListSection", () => {
  it("shows action feedback with and without a trace id", () => {
    renderSection({
      actionFeedback: "Queued.",
      actionRequestId: "req-9",
      documents: [{}],
    });
    expect(screen.getByRole("status")).toHaveTextContent(
      "Queued. (Trace ID: req-9)",
    );
    expect(screen.getByTestId("table")).toBeInTheDocument();
  });

  it("omits the trace id when there is none", () => {
    renderSection({ actionFeedback: "Queued.", documents: [{}] });
    expect(screen.getByRole("status")).toHaveTextContent(/^Queued\.$/);
  });

  it("shows access denied for a forbidden list", () => {
    renderSection({
      listForbidden: true,
      documentsQuery: failedQuery(
        normalizeApiError({
          status: 403,
          payload: null,
          requestId: "req-403",
        }),
      ),
    });
    expect(screen.getByText("accessDenied")).toBeInTheDocument();
    expect(screen.queryByText("noDocumentsFound")).not.toBeInTheDocument();
  });

  it("retries a failed list", async () => {
    const query = failedQuery(new Error("list exploded"));
    renderSection({ documentsQuery: query });
    expect(screen.getByText("list exploded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(query.refetch).toHaveBeenCalledTimes(1);
  });

  it("offers to clear a search without matches", async () => {
    const ctl = renderSection({ debouncedFilenameSearch: "zzz" });
    expect(
      screen.getByText('noDocumentsMatch:{"query":"zzz"}'),
    ).toBeInTheDocument();
    expect(screen.getByTestId("filters")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "clearFilters" }));
    expect(ctl.clearFilters).toHaveBeenCalledTimes(1);
  });

  it("names the filters when no search caused the empty list", () => {
    renderSection();
    expect(screen.getByText("noDocumentsForFilters")).toBeInTheDocument();
  });

  it("offers an upload to roles that can upload", async () => {
    const ctl = renderSection({ isLibraryEmpty: true });
    expect(screen.queryByTestId("filters")).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "uploadDocument" }),
    );
    expect(ctl.setIsUploadModalOpen).toHaveBeenCalledWith(true);
  });

  it("explains that the role cannot upload", () => {
    renderSection({
      isLibraryEmpty: true,
      capabilities: { canUpload: false },
    });
    expect(screen.getByText("roleCannotUpload")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "uploadDocument" }),
    ).not.toBeInTheDocument();
  });
});

describe("DocumentsVirtualRows", () => {
  const documents = [
    { document_id: "d1", filename: "one.pdf" },
  ] as unknown as DocumentListItemResponse[];

  function renderRows() {
    render(
      <table>
        <tbody>
          <DocumentsVirtualRows
            ctl={{} as DocumentsPageController}
            documents={documents}
            columnCount={11}
            scrollElement={null}
          />
        </tbody>
      </table>,
    );
  }

  const spacers = () => document.querySelectorAll('tr[aria-hidden="true"]');

  beforeEach(() => {
    virtual.items = [];
    virtual.total = 0;
  });

  it("renders nothing while there are no virtual items", () => {
    virtual.total = 640;
    renderRows();
    expect(screen.queryByText("one.pdf")).not.toBeInTheDocument();
    expect(spacers()).toHaveLength(0);
  });

  it("keys rows by document id and falls back to the index", () => {
    renderRows();
    expect(virtual.keys).toEqual(["d1", 5]);
  });

  it("pads above and below the window and skips stale indexes", () => {
    virtual.items = [
      { index: 0, start: 64, end: 128 },
      { index: 3, start: 128, end: 192 },
    ];
    virtual.total = 640;
    renderRows();

    expect(screen.getByText("one.pdf").closest("tr")).toHaveAttribute(
      "aria-rowindex",
      "2",
    );
    const [top, bottom] = Array.from(spacers()) as HTMLElement[];
    expect(top.style.height).toBe("64px");
    expect(bottom.style.height).toBe("448px");
    expect(bottom.querySelector("td")).toHaveAttribute("colspan", "11");
    expect(screen.getAllByRole("row", { hidden: true })).toHaveLength(3);
  });
});
