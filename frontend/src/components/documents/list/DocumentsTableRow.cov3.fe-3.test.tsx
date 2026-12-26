import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { DocumentsTable } from "@/components/documents/list/DocumentsTable";
import { DocumentsTableRow } from "@/components/documents/list/DocumentsTableRow";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import type { DocumentListItemResponse } from "@/lib/api/documents";
import { renderWithProviders as render } from "@/test/render";

const tp = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;

const doc = {
  document_id: "d 1",
  filename: "report.pdf",
  file_type: "pdf",
  status: "indexed",
  review_status: "current",
  quality_state: null,
  page_count: null,
  chunk_count: 7,
  collections: [{ collection_id: "c1", name: "Finance" }],
  tags: ["q3", "board"],
  error_message: "partial extraction",
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
} as unknown as DocumentListItemResponse;

function makeCtl(overrides: Record<string, unknown> = {}) {
  return {
    statusFilterOptions: [{ value: "indexed", label: "Indexed" }],
    freshnessFilterOptions: [{ value: "stale", label: "Stale" }],
    qualityFilterOptions: [{ value: "expired", label: "Expired" }],
    setAssignDocumentId: vi.fn(),
    setAssignDocumentName: vi.fn(),
    setAssignSaveError: vi.fn(),
    tp,
    capabilities: { canDelete: true, canReindex: true },
    inspectDocument: vi.fn(),
    selectedIds: new Set<string>(),
    setSelectedIds: vi.fn(),
    setDeleteModalState: vi.fn(),
    reindexMutation: { mutate: vi.fn() },
    downloadMutation: { mutate: vi.fn() },
    pendingDeleteDocumentId: null,
    pendingReindexDocumentId: null,
    pendingDownloadDocumentId: null,
    currentListHref: "/documents?sort_by=created_at",
    documents: [doc],
    selectableDocumentIds: ["d 1"],
    allSelectableSelected: false,
    ...overrides,
  };
}

const asCtl = (ctl: ReturnType<typeof makeCtl>) =>
  ctl as unknown as DocumentsPageController;

/** Keeps real selection state so checkbox updaters run against it. */
function SelectionHarness({
  ctl,
  initial = [],
}: {
  ctl: ReturnType<typeof makeCtl>;
  initial?: string[];
}) {
  const [selectedIds, setSelectedIds] = useState(new Set<string>(initial));
  const live = asCtl({
    ...ctl,
    selectedIds,
    setSelectedIds: setSelectedIds as never,
    allSelectableSelected: selectedIds.has("d 1"),
  });
  return (
    <>
      <output data-testid="selection">{[...selectedIds].join(",")}</output>
      <DocumentsTable ctl={live} />
    </>
  );
}

function renderRow(
  ctl: ReturnType<typeof makeCtl>,
  document: DocumentListItemResponse = doc,
) {
  render(
    <table>
      <tbody>
        <DocumentsTableRow ctl={asCtl(ctl)} document={document} />
      </tbody>
    </table>,
  );
}

const openMenu = () =>
  userEvent.click(
    screen.getByRole("button", {
      name: 'rowActions:{"filename":"report.pdf"}',
    }),
  );

describe("DocumentsTableRow", () => {
  it("shows the name, groups, the error and a normal state in words", () => {
    renderRow(makeCtl());
    expect(screen.getByRole("link", { name: "report.pdf" })).toHaveAttribute(
      "href",
      "/documents/d%201?back=%2Fdocuments%3Fsort_by%3Dcreated_at",
    );
    expect(screen.getByText("Finance, #q3, #board")).toBeInTheDocument();
    expect(screen.getByText("partial extraction")).toBeInTheDocument();
    expect(screen.getByText("Indexed")).toBeInTheDocument();
    expect(screen.getByText("localUpload")).toBeInTheDocument();
    expect(screen.queryByText("Stale")).not.toBeInTheDocument();
  });

  it("names freshness and quality only when they are a problem", () => {
    renderRow(makeCtl(), {
      ...doc,
      status: "failed",
      review_status: "stale",
      quality_state: "expired",
    });
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.getByText("Stale")).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();
  });

  it("names the same problem once", () => {
    renderRow(makeCtl(), {
      ...doc,
      review_status: "stale",
      quality_state: "stale",
    });
    expect(screen.getAllByText("Stale")).toHaveLength(1);
    expect(screen.queryByText("stale")).not.toBeInTheDocument();
  });

  it("omits optional blocks for a bare document", async () => {
    renderRow(makeCtl({ capabilities: { canDelete: false } }), {
      ...doc,
      collections: undefined,
      tags: undefined,
      error_message: null,
    });
    expect(screen.queryByText(/Finance|q3/)).not.toBeInTheDocument();
    expect(screen.queryByText("partial extraction")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await openMenu();
    expect(screen.getByRole("button", { name: "delete" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "reindex" })).toBeDisabled();
  });

  it("runs the row actions from its menu", async () => {
    const ctl = makeCtl();
    renderRow(ctl);
    const choose = async (name: string) => {
      await openMenu();
      await userEvent.click(screen.getByRole("button", { name }));
    };

    await choose("inspect");
    expect(ctl.inspectDocument).toHaveBeenCalledWith("d 1");

    await choose("download");
    expect(ctl.downloadMutation.mutate).toHaveBeenCalledWith({
      documentId: "d 1",
      filename: "report.pdf",
    });

    await choose("reindex");
    expect(ctl.reindexMutation.mutate).toHaveBeenCalledWith("d 1");

    await choose("delete");
    expect(ctl.setDeleteModalState).toHaveBeenCalledWith({
      open: true,
      documentId: "d 1",
      filenames: ["report.pdf"],
    });

    await choose("assignCollections");
    expect(ctl.setAssignDocumentId).toHaveBeenCalledWith("d 1");
    expect(ctl.setAssignDocumentName).toHaveBeenCalledWith("report.pdf");
    expect(ctl.setAssignSaveError).toHaveBeenCalledWith(null);

    await openMenu();
    expect(screen.getByRole("link", { name: "viewDetail" })).toHaveAttribute(
      "href",
      "/documents/d%201?back=%2Fdocuments%3Fsort_by%3Dcreated_at",
    );
  });

  it("disables busy and unavailable actions", async () => {
    renderRow(
      makeCtl({
        pendingDeleteDocumentId: "d 1",
        pendingReindexDocumentId: "d 1",
        pendingDownloadDocumentId: "d 1",
      }),
    );
    await openMenu();
    for (const name of ["download", "reindex", "delete"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
  });

  it("blocks downloading a deleted document", async () => {
    renderRow(makeCtl(), { ...doc, status: "deleted" });
    await openMenu();
    expect(screen.getByRole("button", { name: "download" })).toBeDisabled();
  });
});

describe("DocumentsTable selection", () => {
  const rowName = 'selectDocument:{"filename":"report.pdf"}';

  it("adds and removes a row from the selection", () => {
    render(<SelectionHarness ctl={makeCtl()} />);
    const row = screen.getByRole("checkbox", { name: rowName });

    fireEvent.click(row);
    expect(screen.getByTestId("selection")).toHaveTextContent("d 1");
    fireEvent.click(row);
    expect(screen.getByTestId("selection")).toBeEmptyDOMElement();
  });

  it("selects and clears every selectable row from the header", () => {
    render(<SelectionHarness ctl={makeCtl()} />);
    const all = screen.getByRole("checkbox", { name: "selectAll" });

    fireEvent.click(all);
    expect(screen.getByTestId("selection")).toHaveTextContent("d 1");
    expect(screen.getByRole("checkbox", { name: rowName })).toBeChecked();
    fireEvent.click(all);
    expect(screen.getByTestId("selection")).toBeEmptyDOMElement();
  });

  it("disables select-all without selectable rows and hides it without delete rights", () => {
    const { rerender } = render(
      <DocumentsTable ctl={asCtl(makeCtl({ selectableDocumentIds: [] }))} />,
    );
    expect(screen.getByRole("checkbox", { name: "selectAll" })).toBeDisabled();

    rerender(
      <DocumentsTable
        ctl={asCtl(makeCtl({ capabilities: { canDelete: false } }))}
      />,
    );
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("spans the virtual rows over the columns that are left", () => {
    const documents = Array.from({ length: 201 }, (_, index) => ({
      ...doc,
      document_id: `v-${index}`,
    }));
    render(
      <DocumentsTable
        ctl={asCtl(makeCtl({ documents, capabilities: { canDelete: false } }))}
      />,
    );
    expect(screen.getByTestId("documents-table-virtual")).toBeInTheDocument();
    expect(screen.getAllByRole("columnheader")).toHaveLength(5);
  });
});
