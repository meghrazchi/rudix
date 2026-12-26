import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentsPage } from "@/components/documents/DocumentsPage";

const page = vi.hoisted(() => ({ ctl: {} as Record<string, unknown> }));

vi.mock("@/components/documents/list/useDocumentsPage", () => ({
  useDocumentsPage: () => page.ctl,
}));
vi.mock("@/components/documents/list/DocumentsPageActions", () => ({
  DocumentsPageActions: () => null,
  DocumentsSummary: () => <p>summary</p>,
}));
vi.mock("@/components/documents/list/DocumentsListSection", () => ({
  DocumentsListSection: () => <p>list</p>,
}));
vi.mock("@/components/documents/list/SelectedDocumentPanel", () => ({
  SelectedDocumentPanel: () => null,
}));
vi.mock("@/components/documents/list/DocumentsPageDialogs", () => ({
  DocumentsUploadModal: () => null,
  AssignCollectionsDialog: (props: {
    documentName: string;
    loadingCollections: boolean;
    currentCollectionIds: string[];
    onSave: (ids: string[]) => void;
    onClose: () => void;
  }) => (
    <div data-testid="assign-dialog">
      <p>{`${props.documentName}|${props.loadingCollections}|${props.currentCollectionIds.join(",")}`}</p>
      <button type="button" onClick={() => props.onSave(["c-9"])}>
        save-assign
      </button>
      <button type="button" onClick={props.onClose}>
        close-assign
      </button>
    </div>
  ),
  DeleteConfirmModal: (props: {
    onCancel: () => void;
    onConfirm: () => void;
  }) => (
    <>
      <button type="button" onClick={props.onCancel}>
        cancel-delete
      </button>
      <button type="button" onClick={props.onConfirm}>
        confirm-delete
      </button>
    </>
  ),
}));

const CLOSED = { open: false, documentId: null, filenames: [] };

function makeCtl(overrides: Record<string, unknown> = {}) {
  return {
    tp: (key: string) => key,
    documentsQuery: { isSuccess: true },
    isLibraryEmpty: false,
    isPageDropActive: false,
    handlePageUploadDragOver: vi.fn(),
    handlePageUploadDragLeave: vi.fn(),
    handlePageUploadDrop: vi.fn().mockResolvedValue(undefined),
    uploadCollections: { items: [] },
    assignCollections: { items: [], query: { isLoading: false } },
    assignDocumentId: null,
    setAssignDocumentId: vi.fn(),
    assignDocumentName: "",
    setAssignDocumentName: vi.fn(),
    assignSaveError: null,
    setAssignSaveError: vi.fn(),
    docCollectionsQuery: { isLoading: false, data: undefined },
    assignCollectionsMutation: { isPending: false, mutate: vi.fn() },
    capabilities: { canUpload: true },
    selectedIds: new Set<string>(),
    deleteModalState: CLOSED,
    setDeleteModalState: vi.fn(),
    deleteMutation: { mutate: vi.fn() },
    bulkDeleteMutation: { mutate: vi.fn() },
    ...overrides,
  };
}

describe("DocumentsPage dialog wiring", () => {
  beforeEach(() => {
    page.ctl = makeCtl();
  });

  it("passes current collections to the assign dialog and resets on close", () => {
    const ctl = makeCtl({
      assignDocumentId: "doc-1",
      assignDocumentName: "report.pdf",
      docCollectionsQuery: {
        isLoading: true,
        data: { items: [{ collection_id: "c-1" }, { collection_id: "c-2" }] },
      },
    });
    page.ctl = ctl;
    render(<DocumentsPage />);

    expect(screen.getByText("report.pdf|true|c-1,c-2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "save-assign" }));
    expect(ctl.assignCollectionsMutation.mutate).toHaveBeenCalledWith(["c-9"]);

    fireEvent.click(screen.getByRole("button", { name: "close-assign" }));
    expect(ctl.setAssignDocumentId).toHaveBeenCalledWith(null);
    expect(ctl.setAssignDocumentName).toHaveBeenCalledWith("");
    expect(ctl.setAssignSaveError).toHaveBeenCalledWith(null);
  });

  it("defaults to no current collections while none are loaded", () => {
    page.ctl = makeCtl({
      assignDocumentId: "doc-1",
      assignDocumentName: "report.pdf",
    });
    render(<DocumentsPage />);

    expect(screen.getByText("report.pdf|false|")).toBeInTheDocument();
  });

  it("closes the delete dialog without deleting on cancel", () => {
    const ctl = makeCtl();
    page.ctl = ctl;
    render(<DocumentsPage />);
    expect(screen.queryByTestId("assign-dialog")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "cancel-delete" }));

    expect(ctl.setDeleteModalState).toHaveBeenCalledWith(CLOSED);
    expect(ctl.deleteMutation.mutate).not.toHaveBeenCalled();
    expect(ctl.bulkDeleteMutation.mutate).not.toHaveBeenCalled();
  });

  it("deletes the single targeted document on confirm", () => {
    const ctl = makeCtl({
      deleteModalState: {
        open: true,
        documentId: "doc-7",
        filenames: ["a.pdf"],
      },
      selectedIds: new Set(["doc-1"]),
    });
    page.ctl = ctl;
    render(<DocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: "confirm-delete" }));

    expect(ctl.deleteMutation.mutate).toHaveBeenCalledWith("doc-7");
    expect(ctl.bulkDeleteMutation.mutate).not.toHaveBeenCalled();
    expect(ctl.setDeleteModalState).toHaveBeenCalledWith(CLOSED);
  });

  it("bulk deletes the selection when no single document is targeted", () => {
    const ctl = makeCtl({
      deleteModalState: {
        open: true,
        documentId: null,
        filenames: ["a.pdf", "b.pdf"],
      },
      selectedIds: new Set(["doc-1", "doc-2"]),
    });
    page.ctl = ctl;
    render(<DocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: "confirm-delete" }));

    expect(ctl.bulkDeleteMutation.mutate).toHaveBeenCalledWith([
      "doc-1",
      "doc-2",
    ]);
    expect(ctl.deleteMutation.mutate).not.toHaveBeenCalled();
  });
});

describe("DocumentsPage drop area and summary", () => {
  it("takes files dropped anywhere on the page", () => {
    const ctl = makeCtl({ isPageDropActive: true });
    page.ctl = ctl;
    render(<DocumentsPage />);

    const list = screen.getByText("list");
    fireEvent.dragOver(list);
    fireEvent.dragLeave(list);
    fireEvent.drop(list);

    expect(ctl.handlePageUploadDragOver).toHaveBeenCalledTimes(1);
    expect(ctl.handlePageUploadDragLeave).toHaveBeenCalledTimes(1);
    expect(ctl.handlePageUploadDrop).toHaveBeenCalledTimes(1);
    expect(screen.getByText("dropToUpload")).toBeInTheDocument();
  });

  it("shows the summary only for a loaded library with documents", () => {
    page.ctl = makeCtl();
    const { rerender } = render(<DocumentsPage />);
    expect(screen.getByText("summary")).toBeInTheDocument();
    expect(screen.queryByText("dropToUpload")).not.toBeInTheDocument();

    page.ctl = makeCtl({ isLibraryEmpty: true });
    rerender(<DocumentsPage />);
    expect(screen.queryByText("summary")).not.toBeInTheDocument();

    page.ctl = makeCtl({ documentsQuery: { isSuccess: false } });
    rerender(<DocumentsPage />);
    expect(screen.queryByText("summary")).not.toBeInTheDocument();
  });
});
