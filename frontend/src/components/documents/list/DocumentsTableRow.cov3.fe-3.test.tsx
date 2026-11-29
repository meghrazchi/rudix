import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { DocumentsTable } from "@/components/documents/list/DocumentsTable";
import { DocumentsTableRow } from "@/components/documents/list/DocumentsTableRow";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import type { DocumentListItemResponse } from "@/lib/api/documents";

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
    freshnessFilterOptions: [{ value: "current", label: "Current" }],
    qualityFilterOptions: [{ value: "unreviewed", label: "Unreviewed" }],
    setAssignDocumentId: vi.fn(),
    setAssignDocumentName: vi.fn(),
    setAssignSaveError: vi.fn(),
    tp,
    capabilities: { canDelete: true, canReindex: true },
    setSelectedDocumentId: vi.fn(),
    setChunksOffset: vi.fn(),
    setActionFeedback: vi.fn(),
    setActionRequestId: vi.fn(),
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

describe("DocumentsTableRow", () => {
  it("shows collections, tags, the error and badge defaults", () => {
    renderRow(makeCtl());
    expect(screen.getByText("Finance")).toBeInTheDocument();
    expect(screen.getByText("q3")).toBeInTheDocument();
    expect(screen.getByText("board")).toBeInTheDocument();
    expect(screen.getByText("partial extraction")).toBeInTheDocument();
    expect(screen.getByText("Unreviewed")).toBeInTheDocument();
    expect(screen.getByText("-")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "viewDetail" })).toHaveAttribute(
      "href",
      "/documents/d%201?back=%2Fdocuments%3Fsort_by%3Dcreated_at",
    );
  });

  it("omits optional blocks for a bare document", () => {
    renderRow(makeCtl({ capabilities: { canDelete: false } }), {
      ...doc,
      collections: [],
      tags: undefined,
      error_message: null,
      page_count: 3,
    });
    expect(screen.queryByText("Finance")).not.toBeInTheDocument();
    expect(screen.queryByText("q3")).not.toBeInTheDocument();
    expect(screen.queryByText("partial extraction")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "delete" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "reindex" })).toBeDisabled();
  });

  it("runs the row actions", async () => {
    const ctl = makeCtl();
    renderRow(ctl);

    await userEvent.click(screen.getByRole("button", { name: "inspect" }));
    expect(ctl.setSelectedDocumentId).toHaveBeenCalledWith("d 1");
    expect(ctl.setChunksOffset).toHaveBeenCalledWith(0);
    expect(ctl.setActionFeedback).toHaveBeenCalledWith(null);
    expect(ctl.setActionRequestId).toHaveBeenCalledWith(null);

    await userEvent.click(screen.getByRole("button", { name: "download" }));
    expect(ctl.downloadMutation.mutate).toHaveBeenCalledWith({
      documentId: "d 1",
      filename: "report.pdf",
    });

    await userEvent.click(screen.getByRole("button", { name: "reindex" }));
    expect(ctl.reindexMutation.mutate).toHaveBeenCalledWith("d 1");

    await userEvent.click(screen.getByRole("button", { name: "delete" }));
    expect(ctl.setDeleteModalState).toHaveBeenCalledWith({
      open: true,
      documentId: "d 1",
      filenames: ["report.pdf"],
    });

    await userEvent.click(
      screen.getByRole("button", { name: "assignCollections" }),
    );
    expect(ctl.setAssignDocumentId).toHaveBeenCalledWith("d 1");
    expect(ctl.setAssignDocumentName).toHaveBeenCalledWith("report.pdf");
    expect(ctl.setAssignSaveError).toHaveBeenCalledWith(null);
  });

  it("disables busy and unavailable actions", () => {
    renderRow(
      makeCtl({
        pendingDeleteDocumentId: "d 1",
        pendingReindexDocumentId: "d 1",
        pendingDownloadDocumentId: "d 1",
      }),
    );
    for (const name of ["download", "reindex", "delete"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
  });

  it("blocks downloading a deleted document", () => {
    renderRow(makeCtl(), { ...doc, status: "deleted" });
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
});
