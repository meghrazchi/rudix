import { QueryClient } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CollectionDetailDrawer } from "@/components/collections/CollectionDetailDrawer";
import { resolveCollectionCapabilities } from "@/components/collections/collection-format";
import type { CollectionDetailResponse } from "@/lib/api/collections";
import type { AppRole } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getCollection: vi.fn(),
  listCollectionDocuments: vi.fn(),
  refreshCollectionRules: vi.fn(),
  removeDocumentFromCollection: vi.fn(),
  addDocumentToCollection: vi.fn(),
  getCollectionPolicy: vi.fn(),
  listDocuments: vi.fn(),
}));

vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return {
    ...actual,
    getCollection: (...a: unknown[]) => mockApi.getCollection(...a),
    listCollectionDocuments: (...a: unknown[]) =>
      mockApi.listCollectionDocuments(...a),
    refreshCollectionRules: (...a: unknown[]) =>
      mockApi.refreshCollectionRules(...a),
    removeDocumentFromCollection: (...a: unknown[]) =>
      mockApi.removeDocumentFromCollection(...a),
    addDocumentToCollection: (...a: unknown[]) =>
      mockApi.addDocumentToCollection(...a),
    getCollectionPolicy: (...a: unknown[]) => mockApi.getCollectionPolicy(...a),
  };
});

vi.mock("@/lib/api/documents", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/documents")>();
  return {
    ...actual,
    listDocuments: (...a: unknown[]) => mockApi.listDocuments(...a),
  };
});

vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({ listMembersEnabled: false }),
  listTeamMembers: vi.fn(),
}));

function detail(
  overrides: Partial<CollectionDetailResponse> = {},
): CollectionDetailResponse {
  return {
    collection_id: "col-1",
    name: "Handbook",
    description: "All the docs",
    owner_id: "user-1",
    owner_email: "owner@example.com",
    document_count: 5,
    indexed_count: 4,
    access_policy: "admin_only",
    is_dynamic: false,
    last_rule_evaluated_at: null,
    created_at: "2026-05-01T10:00:00Z",
    updated_at: "2026-05-20T12:00:00Z",
    created_by_email: "owner@example.com",
    rule_schema: null,
    ...overrides,
  };
}

function doc(id: string, fileType = "pdf", status = "indexed") {
  return {
    document_id: id,
    filename: `${id}.${fileType}`,
    file_type: fileType,
    status,
    page_count: 1,
    chunk_count: 1,
    error_message: null,
    error_details: null,
    created_at: "2026-05-19T09:30:00Z",
    updated_at: "2026-05-20T08:00:00Z",
  };
}

function docPage(...items: unknown[]) {
  return { items, total: items.length };
}

function httpError(status: number, requestId?: string) {
  return Object.assign(new Error(`http ${status}`), { status, requestId });
}

const onClose = vi.fn();
const onEdit = vi.fn();

// "member" can edit and manage documents but not the access policy.
function renderDrawer(role: AppRole = "member") {
  return renderWithProviders(
    <CollectionDetailDrawer
      collectionId="col-1"
      capabilities={resolveCollectionCapabilities(role)}
      onClose={onClose}
      onEdit={onEdit}
    />,
    {
      // useInfiniteList passes `retry: undefined`, so failures are retried;
      // no delay keeps the error state immediate.
      queryClient: new QueryClient({
        defaultOptions: {
          queries: { retry: false, retryDelay: 0 },
          mutations: { retry: false },
        },
      }),
    },
  );
}

/** Answers the question of the confirm dialog with "Remove". */
async function confirmRemoval() {
  const dialog = screen.getByRole("dialog", { name: /Remove/ });
  await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
}

beforeEach(() => {
  vi.clearAllMocks();
  mockApi.getCollection.mockResolvedValue(detail());
  mockApi.listCollectionDocuments.mockResolvedValue(docPage());
  mockApi.removeDocumentFromCollection.mockResolvedValue({});
  mockApi.addDocumentToCollection.mockResolvedValue({});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("CollectionDetailDrawer query states", () => {
  it("shows the loading state with a fallback title and closes", async () => {
    mockApi.getCollection.mockReturnValue(new Promise(() => {}));
    renderDrawer();
    expect(screen.getByText("Loading collection…")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Collection Details" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows the access denied state", async () => {
    mockApi.getCollection.mockRejectedValue(httpError(403, "req-d"));
    renderDrawer();
    expect(await screen.findByText("Access denied")).toBeInTheDocument();
    expect(screen.getByText("req-d")).toBeInTheDocument();
  });

  it("retries after a load failure", async () => {
    mockApi.getCollection.mockRejectedValueOnce(new Error("detail broke"));
    renderDrawer();
    expect(await screen.findByText("detail broke")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Access Policy")).toBeInTheDocument();
  });

  it("passes the loaded collection to onEdit and links to chat", async () => {
    renderDrawer();
    await screen.findByText("Access Policy");
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(onEdit).toHaveBeenCalledWith(detail());
    expect(screen.getByRole("link", { name: "Ask in Chat" })).toHaveAttribute(
      "href",
      "/chat?collection_id=col-1",
    );
  });
});

describe("drawer overview", () => {
  it("shows a read-only policy card for a member", async () => {
    renderDrawer();
    expect(await screen.findByText("All the docs")).toBeInTheDocument();
    expect(screen.getByText("4 of 5 indexed")).toBeInTheDocument();
    expect(screen.getByText("owner@example.com")).toBeInTheDocument();
    expect(screen.getByText("Admin-only")).toBeInTheDocument();
    expect(screen.queryByText("Rules")).not.toBeInTheDocument();
  });

  it.each<[number, number, string]>([
    [4, 4, "4"],
    [4, 1, "1 of 4 indexed"],
    [0, 0, "0"],
  ])(
    "shows %i documents with %i indexed as %s",
    async (total, indexed, expected) => {
      mockApi.getCollection.mockResolvedValue(
        detail({
          document_count: total,
          indexed_count: indexed,
          description: null,
          owner_email: null,
        }),
      );
      renderDrawer();
      expect(await screen.findByText(expected)).toBeInTheDocument();
      expect(screen.getByText("-")).toBeInTheDocument();
      expect(screen.queryByText("All the docs")).not.toBeInTheDocument();
    },
  );

  it("lists dynamic rules and reports a refresh", async () => {
    mockApi.getCollection.mockResolvedValue(
      detail({
        is_dynamic: true,
        last_rule_evaluated_at: new Date().toISOString(),
        rule_schema: {
          logic: "or",
          conditions: [
            { field: "file_type", operator: "in", value: ["pdf", "txt"] },
            { field: "tags", operator: "contains", value: "hr" },
          ],
        },
      }),
    );
    mockApi.refreshCollectionRules.mockResolvedValue({ matched_count: 1 });
    renderDrawer();

    expect(await screen.findByText("PDF, TXT")).toBeInTheDocument();
    expect(screen.getByText("hr")).toBeInTheDocument();
    expect(screen.getByText("Matches any of these")).toBeInTheDocument();
    expect(screen.getByText(/Last checked/)).toBeInTheDocument();
    expect(
      screen.getByText(/No document matches the rules yet/),
    ).toBeInTheDocument();
    // Dynamic membership cannot be edited by hand.
    expect(
      screen.queryByRole("button", { name: "Add documents" }),
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Refresh now/ }));
    expect(
      await screen.findByText("Rules refreshed: 1 document matched."),
    ).toBeInTheDocument();
    expect(mockApi.refreshCollectionRules).toHaveBeenCalledWith("col-1");
  });

  it("pluralizes the refresh result and shows the all-conditions label", async () => {
    mockApi.getCollection.mockResolvedValue(
      detail({
        is_dynamic: true,
        rule_schema: {
          logic: "and",
          conditions: [{ field: "language", operator: "eq", value: "de" }],
        },
      }),
    );
    mockApi.refreshCollectionRules.mockResolvedValue({ matched_count: 2 });
    renderDrawer();
    expect(await screen.findByText("Matches all of these")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Refresh now/ }));
    expect(
      await screen.findByText("Rules refreshed: 2 documents matched."),
    ).toBeInTheDocument();
  });

  it("shows the pending and failed refresh states", async () => {
    mockApi.getCollection.mockResolvedValue(detail({ is_dynamic: true }));
    let reject: (error: Error) => void = () => {};
    mockApi.refreshCollectionRules.mockReturnValue(
      new Promise((_resolve, rej) => {
        reject = rej;
      }),
    );
    renderDrawer();
    expect(await screen.findByText(/No rules/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Refresh now/ }));
    expect(
      await screen.findByRole("button", { name: /Refreshing…/ }),
    ).toBeDisabled();

    reject(new Error("refresh failed"));
    expect(await screen.findByText("refresh failed")).toBeInTheDocument();
  });

  it("hides edit and refresh controls from a viewer", async () => {
    mockApi.getCollection.mockResolvedValue(detail({ is_dynamic: true }));
    renderDrawer("viewer");
    await screen.findByText("Rules");
    expect(
      screen.queryByRole("button", { name: /Refresh now/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});

describe("drawer documents", () => {
  beforeEach(() => {
    mockApi.listCollectionDocuments.mockResolvedValue(
      docPage(
        doc("a"),
        doc("b", "docx", "processing"),
        doc("c", "txt", "failed"),
      ),
    );
  });

  it("shows the status of every document", async () => {
    renderDrawer();
    expect(await screen.findByText("a.pdf")).toBeInTheDocument();
    expect(screen.getByText("Processing")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Indexed")).toBeInTheDocument();
    expect(screen.getByText("3 total")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "a.pdf" });
    expect(link).toHaveAttribute("href", "/documents/a");
    link.addEventListener("click", (event) => event.preventDefault());
    await userEvent.click(link);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("removes a document only after confirmation", async () => {
    renderDrawer();
    await screen.findByText("a.pdf");
    const remove = screen.getAllByRole("button", { name: "Remove" })[0]!;

    await userEvent.click(remove);
    expect(
      screen.getByText('Remove "a.pdf" from this collection?'),
    ).toBeInTheDocument();
    // Escape closes the question only, not the drawer under it.
    await userEvent.keyboard("{Escape}");
    expect(
      screen.queryByText('Remove "a.pdf" from this collection?'),
    ).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(mockApi.removeDocumentFromCollection).not.toHaveBeenCalled();

    await userEvent.click(remove);
    await confirmRemoval();
    expect(
      await screen.findByText("Document removed from collection."),
    ).toBeInTheDocument();
    expect(mockApi.removeDocumentFromCollection).toHaveBeenCalledWith(
      "col-1",
      "a",
    );
  });

  it("reports a removal failure", async () => {
    mockApi.removeDocumentFromCollection.mockRejectedValue(
      new Error("remove failed"),
    );
    renderDrawer();
    await screen.findByText("a.pdf");
    await userEvent.click(
      screen.getAllByRole("button", { name: "Remove" })[0]!,
    );
    await confirmRemoval();
    expect(await screen.findByText("remove failed")).toBeInTheDocument();
  });

  it("hides manage and remove controls from a viewer", async () => {
    renderDrawer("viewer");
    await screen.findByText("a.pdf");
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add documents" })).toBeNull();
  });

  it("retries the document list after a failure", async () => {
    mockApi.listCollectionDocuments.mockReset();
    mockApi.listCollectionDocuments.mockRejectedValue(new Error("docs broke"));
    renderDrawer();
    expect(await screen.findByText("docs broke")).toBeInTheDocument();

    mockApi.listCollectionDocuments.mockResolvedValue(docPage(doc("z")));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("z.pdf")).toBeInTheDocument();
  });

  it("shows the document loading state", async () => {
    mockApi.listCollectionDocuments.mockReturnValue(new Promise(() => {}));
    renderDrawer();
    expect(await screen.findByText("Loading documents…")).toBeInTheDocument();
    expect(screen.getByText("0 total")).toBeInTheDocument();
  });
});

describe("drawer manage documents", () => {
  beforeEach(() => {
    mockApi.listCollectionDocuments.mockResolvedValue(docPage(doc("a")));
    mockApi.listDocuments.mockResolvedValue({
      items: [doc("a"), doc("b")],
      total: 2,
    });
  });

  async function openPicker() {
    renderDrawer();
    await screen.findByText("a.pdf");
    await userEvent.click(
      screen.getByRole("button", { name: "Add documents" }),
    );
    const heading = screen.getByRole("heading", { name: "Manage documents" });
    await screen.findByRole("checkbox", { name: "b.pdf" });
    return heading;
  }

  it("adds and removes the changed documents", async () => {
    await openPicker();
    await screen.findByText("1 document selected");
    await userEvent.click(screen.getByRole("checkbox", { name: "a.pdf" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "b.pdf" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Update documents" }),
    );

    expect(
      await screen.findByText("Collection documents updated."),
    ).toBeInTheDocument();
    expect(mockApi.addDocumentToCollection.mock.calls).toEqual([
      ["col-1", "b"],
    ]);
    expect(mockApi.removeDocumentFromCollection.mock.calls).toEqual([
      ["col-1", "a"],
    ]);
    expect(
      screen.queryByRole("heading", { name: "Manage documents" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the picker open with the save error until cancelled", async () => {
    mockApi.addDocumentToCollection.mockRejectedValue(new Error("add failed"));
    const heading = await openPicker();
    await userEvent.click(screen.getByRole("checkbox", { name: "b.pdf" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Update documents" }),
    );
    expect(await screen.findByText("add failed")).toBeInTheDocument();
    expect(heading).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(heading).not.toBeInTheDocument());
    expect(screen.queryByText("add failed")).not.toBeInTheDocument();
  });

  it("opens the picker from the empty state", async () => {
    mockApi.listCollectionDocuments.mockResolvedValue(docPage());
    renderDrawer();
    await screen.findByText("No documents yet.");
    await userEvent.click(
      screen.getByRole("button", { name: "Add documents" }),
    );
    expect(
      screen.getByRole("heading", { name: "Manage documents" }),
    ).toBeInTheDocument();
  });
});
