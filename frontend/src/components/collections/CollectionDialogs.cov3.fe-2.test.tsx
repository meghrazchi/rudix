import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AssignCollectionsDialog } from "@/components/collections/AssignCollectionsDialog";
import {
  CollectionDialog,
  DEFAULT_FORM,
} from "@/components/collections/CollectionDialog";
import { ManageCollectionDocumentsDialog } from "@/components/collections/ManageCollectionDocumentsDialog";
import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({ listDocuments: vi.fn() }));

vi.mock("@/lib/api/documents", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/documents")>();
  return {
    ...actual,
    listDocuments: (...a: unknown[]) => mockApi.listDocuments(...a),
  };
});

const onSave = vi.fn();
const onClose = vi.fn();

function backdrop(): HTMLElement {
  return screen.getByTestId("overlay-backdrop");
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("CollectionDialog", () => {
  function renderDialog(
    props: Partial<Parameters<typeof CollectionDialog>[0]> = {},
  ) {
    return renderWithProviders(
      <CollectionDialog
        title="Form"
        initial={DEFAULT_FORM}
        saving={false}
        saveError={null}
        onSave={onSave}
        onClose={onClose}
        {...props}
      />,
    );
  }

  it("focuses the name and rejects an over-long one", async () => {
    renderDialog({ initial: { ...DEFAULT_FORM, name: "x".repeat(121) } });
    await waitFor(() =>
      expect(
        screen.getByPlaceholderText("e.g. Engineering Handbook"),
      ).toHaveFocus(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      screen.getByText("Name must be 120 characters or fewer."),
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("submits description, policy, and dynamic rules", async () => {
    renderDialog({ initial: { ...DEFAULT_FORM, name: "Docs" } });
    await waitFor(() => expect(screen.getByDisplayValue("Docs")).toHaveFocus());
    await userEvent.type(
      screen.getByPlaceholderText(/describe this collection/),
      "About",
    );
    await userEvent.selectOptions(
      screen.getByLabelText("Access Policy"),
      "admin_only",
    );
    expect(
      screen.getByText(
        "Only organization owners and admins can access this collection.",
      ),
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Fill by rules" }),
    );
    await userEvent.selectOptions(screen.getByLabelText("Match"), "or");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(onSave).toHaveBeenCalledWith({
      name: "Docs",
      description: "About",
      access_policy: "admin_only",
      is_dynamic: true,
      rule_schema: { ...DEFAULT_FORM.rule_schema, logic: "or" },
    });
  });

  it("shows the save error and the saving state", () => {
    renderDialog({ saving: true, saveError: "Server said no" });
    expect(screen.getByText("Server said no")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
  });

  it("closes from the backdrop, close and cancel only", async () => {
    renderDialog();
    await userEvent.click(screen.getByRole("heading", { name: "Form" }));
    expect(onClose).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.click(backdrop());
    expect(onClose).toHaveBeenCalledTimes(3);
  });
});

describe("AssignCollectionsDialog", () => {
  function item(id: string, name: string): CollectionListItemResponse {
    return {
      collection_id: id,
      name,
      description: null,
      owner_id: "user-1",
      owner_email: "a@example.com",
      document_count: 2,
      indexed_count: 2,
      access_policy: "org_wide",
      is_dynamic: false,
      last_rule_evaluated_at: null,
      created_at: "2026-05-01T10:00:00Z",
      updated_at: "2026-05-01T10:00:00Z",
    };
  }

  const items = [item("c1", "One"), item("c2", "Two")];

  function dialog(
    props: Partial<Parameters<typeof AssignCollectionsDialog>[0]> = {},
  ) {
    return (
      <AssignCollectionsDialog
        collectionList={items}
        loadingCollections={false}
        documentName="report.pdf"
        currentCollectionIds={["c1"]}
        saving={false}
        saveError={null}
        onSave={onSave}
        onClose={onClose}
        {...props}
      />
    );
  }

  it("toggles membership and saves the selection", async () => {
    renderWithProviders(dialog());
    const one = screen.getByRole("checkbox", { name: /One/ });
    const two = screen.getByRole("checkbox", { name: /Two/ });
    expect(one).toBeChecked();
    await userEvent.click(one);
    await userEvent.click(two);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(onSave).toHaveBeenCalledWith(["c2"]);
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
  });

  it("adopts the current ids once loading finishes", async () => {
    const view = renderWithProviders(
      dialog({ loadingCollections: true, currentCollectionIds: [] }),
    );
    expect(screen.getByText("Loading collections…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    view.rerender(dialog({ currentCollectionIds: ["c2"] }));
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: /Two/ })).toBeChecked(),
    );
    expect(screen.getByRole("checkbox", { name: /One/ })).not.toBeChecked();
  });

  it("wires server search and load more", async () => {
    const setSearch = vi.fn();
    const loadMore = vi.fn();
    const search = {
      search: "",
      setSearch,
      total: 4,
      hasMore: true,
      isLoadingMore: false,
      loadMore,
    } as unknown as CollectionSearchList;
    renderWithProviders(dialog({ collectionSearch: search }));

    await userEvent.type(
      screen.getByLabelText("Search: Assign to Collections"),
      "q",
    );
    expect(setSearch).toHaveBeenCalledWith("q");
    expect(screen.getByText(/Showing 2 of 4/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(loadMore).toHaveBeenCalledTimes(1);
  });

  it("shows empty, error, and saving states", () => {
    renderWithProviders(
      dialog({ collectionList: [], saving: true, saveError: "assign failed" }),
    );
    expect(screen.getByText("No collections found.")).toBeInTheDocument();
    expect(screen.getByText("assign failed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
  });

  it("closes from the backdrop but not from the panel", async () => {
    renderWithProviders(dialog());
    await userEvent.click(screen.getByText("report.pdf"));
    expect(onClose).not.toHaveBeenCalled();
    await userEvent.click(backdrop());
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("ManageCollectionDocumentsDialog", () => {
  function doc(id: string, label: string | null = null) {
    return {
      document_id: id,
      filename: `${id}.pdf`,
      source_provider_label: label,
    };
  }

  function renderPicker(
    props: Partial<Parameters<typeof ManageCollectionDocumentsDialog>[0]> = {},
  ) {
    return renderWithProviders(
      <ManageCollectionDocumentsDialog
        collectionName="Handbook"
        initialDocumentIds={[]}
        saving={false}
        saveError={null}
        onClose={onClose}
        onSave={onSave}
        {...props}
      />,
      { queryClient: createTestQueryClient() },
    );
  }

  function selectAll(): HTMLInputElement {
    return screen.getByRole("checkbox", { name: "Select all on this page" });
  }

  it("tracks single and page-wide selection", async () => {
    mockApi.listDocuments.mockResolvedValue({
      items: [doc("a", "Google Drive"), doc("b")],
      total: 2,
    });
    renderPicker();
    const first = await screen.findByRole("checkbox", { name: "a.pdf" });
    expect(screen.getByText("Google Drive")).toBeInTheDocument();
    expect(screen.getByText("Indexed document")).toBeInTheDocument();

    await userEvent.click(first);
    expect(selectAll().indeterminate).toBe(true);
    expect(selectAll()).not.toBeChecked();
    await userEvent.click(first);
    expect(screen.getByText("0 documents selected")).toBeInTheDocument();

    await userEvent.click(selectAll());
    expect(selectAll()).toBeChecked();
    await userEvent.click(selectAll());
    expect(selectAll()).not.toBeChecked();
    await userEvent.click(screen.getByRole("checkbox", { name: "b.pdf" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Update documents" }),
    );
    expect(onSave).toHaveBeenCalledWith(["b"]);
  });

  it("sends the trimmed search and reports no matches", async () => {
    mockApi.listDocuments.mockResolvedValue({ items: [], total: 0 });
    renderPicker();
    expect(
      await screen.findByText("No documents match your search."),
    ).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 1")).toBeInTheDocument();

    await waitFor(() => expect(screen.getByRole("searchbox")).toHaveFocus());
    await userEvent.type(screen.getByRole("searchbox"), " hr ");
    await waitFor(() =>
      expect(mockApi.listDocuments).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: "hr", offset: 0 }),
      ),
    );
  });

  it("retries a failed document load", async () => {
    mockApi.listDocuments.mockRejectedValueOnce(new Error("list broke"));
    mockApi.listDocuments.mockResolvedValue({ items: [doc("a")], total: 1 });
    renderPicker();
    expect(await screen.findByText("list broke")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByRole("checkbox", { name: "a.pdf" }),
    ).toBeInTheDocument();
  });

  it("shows the saving state, the save error, and closes", async () => {
    mockApi.listDocuments.mockReturnValue(new Promise(() => {}));
    renderPicker({ saving: true, saveError: "could not save" });
    expect(screen.getByText("Loading documents…")).toBeInTheDocument();
    expect(screen.getByText("could not save")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();

    await userEvent.click(screen.getByText("Handbook"));
    expect(onClose).not.toHaveBeenCalled();
    await userEvent.click(backdrop());
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
