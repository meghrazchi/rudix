import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_FORM } from "@/components/collections/CollectionDialog";
import { CollectionsPage } from "@/components/collections/CollectionsPage";
import { useCollectionsPage } from "@/components/collections/useCollectionsPage";
import type { CollectionDetailResponse } from "@/lib/api/collections";
import type { AppRole, SessionState } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

const mockAuth = vi.hoisted(() => ({ role: "admin" }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "admin@example.com",
        role: mockAuth.role as AppRole,
        organizationId: "org-1",
        organizationName: "Acme",
        accessToken: "token",
        refreshToken: null,
      },
    } as SessionState,
    signOut: vi.fn(),
  }),
}));

const mockApi = vi.hoisted(() => ({
  listCollections: vi.fn(),
  getCollection: vi.fn(),
  createCollection: vi.fn(),
  updateCollection: vi.fn(),
  deleteCollection: vi.fn(),
  setCollectionRules: vi.fn(),
  listCollectionDocuments: vi.fn(),
  getCollectionPolicy: vi.fn(),
}));

vi.mock("@/lib/api/collections", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/collections")>();
  return {
    ...actual,
    listCollections: (...a: unknown[]) => mockApi.listCollections(...a),
    getCollection: (...a: unknown[]) => mockApi.getCollection(...a),
    createCollection: (...a: unknown[]) => mockApi.createCollection(...a),
    updateCollection: (...a: unknown[]) => mockApi.updateCollection(...a),
    deleteCollection: (...a: unknown[]) => mockApi.deleteCollection(...a),
    setCollectionRules: (...a: unknown[]) => mockApi.setCollectionRules(...a),
    listCollectionDocuments: (...a: unknown[]) =>
      mockApi.listCollectionDocuments(...a),
    getCollectionPolicy: (...a: unknown[]) => mockApi.getCollectionPolicy(...a),
  };
});

vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => ({ listMembersEnabled: false }),
  listTeamMembers: vi.fn(),
}));

function collection(
  id: string,
  name: string,
  overrides: Partial<CollectionDetailResponse> = {},
): CollectionDetailResponse {
  return {
    collection_id: id,
    name,
    description: null,
    owner_id: "owner-id-1",
    owner_email: "admin@example.com",
    document_count: 5,
    indexed_count: 4,
    access_policy: "org_wide",
    is_dynamic: false,
    last_rule_evaluated_at: null,
    created_at: "2026-05-01T10:00:00Z",
    updated_at: "2026-05-20T12:00:00Z",
    created_by_email: "admin@example.com",
    rule_schema: null,
    ...overrides,
  };
}

const beta = collection("col-b", "Beta", {
  document_count: 10,
  indexed_count: 10,
});
const alpha = collection("col-a", "Alpha", {
  document_count: 2,
  indexed_count: 0,
  owner_email: null,
  access_policy: "admin_only",
});
const gamma = collection("col-g", "Gamma", {
  document_count: 0,
  indexed_count: 0,
});

function listOf(...items: CollectionDetailResponse[]) {
  return { items, total: items.length };
}

function httpError(status: number, requestId?: string) {
  return Object.assign(new Error(`http ${status}`), { status, requestId });
}

function newClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, retryDelay: 0 },
      mutations: { retry: false },
    },
  });
}

function renderPage() {
  return renderWithProviders(<CollectionsPage />, {
    queryClient: newClient(),
  });
}

function cardHeading(name: string) {
  return screen.getByRole("heading", { level: 4, name });
}

function cardNames() {
  return screen
    .getAllByRole("heading", { level: 4 })
    .map((h) => h.textContent)
    .filter((t) => t !== "Create New Collection");
}

function backdrop() {
  return document.querySelector<HTMLElement>("div.fixed.inset-0.z-40");
}

beforeEach(() => {
  vi.clearAllMocks();
  mockAuth.role = "admin";
  mockApi.listCollections.mockResolvedValue(listOf(beta, alpha, gamma));
  mockApi.getCollection.mockResolvedValue(collection("col-a", "Drawer detail"));
  mockApi.listCollectionDocuments.mockResolvedValue({ items: [], total: 0 });
  mockApi.getCollectionPolicy.mockResolvedValue({
    collection_id: "col-a",
    access_policy: "org_wide",
    grants: [],
  });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("CollectionsPage availability and errors", () => {
  it("does not query when collections are disabled", () => {
    vi.stubEnv("NEXT_PUBLIC_FEATURE_COLLECTIONS_ENABLED", "false");
    renderPage();
    expect(screen.getByText("Collections not available")).toBeInTheDocument();
    expect(mockApi.listCollections).not.toHaveBeenCalled();
  });

  it("explains a missing endpoint without retrying", async () => {
    mockApi.listCollections.mockRejectedValue(httpError(404));
    renderPage();
    expect(
      await screen.findByText("Collections not yet available"),
    ).toBeInTheDocument();
    expect(mockApi.listCollections).toHaveBeenCalledTimes(1);
  });

  it("shows the forbidden state with the trace id", async () => {
    mockApi.listCollections.mockRejectedValue(httpError(403, "req-list"));
    renderPage();
    expect(
      await screen.findByText("Collections access denied"),
    ).toBeInTheDocument();
    expect(screen.getByText("req-list")).toBeInTheDocument();
  });

  it("retries other failures twice, then offers a manual retry", async () => {
    mockApi.listCollections.mockRejectedValue(httpError(500));
    renderPage();
    expect(await screen.findByText("http 500")).toBeInTheDocument();
    expect(mockApi.listCollections).toHaveBeenCalledTimes(3);

    mockApi.listCollections.mockResolvedValue(listOf(beta));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Beta")).toBeInTheDocument();
  });
});

describe("CollectionsPage toolbar", () => {
  it("sorts by name and document count", async () => {
    renderPage();
    await screen.findByText("Beta");
    expect(cardNames()).toEqual(["Beta", "Alpha", "Gamma"]);
    // Cards fall back to the owner id when there is no email.
    expect(screen.getByText("owner-id-1")).toBeInTheDocument();

    const sort = screen.getByDisplayValue("Last Updated");
    await userEvent.selectOptions(sort, "name");
    expect(cardNames()).toEqual(["Alpha", "Beta", "Gamma"]);
    await userEvent.selectOptions(sort, "docs");
    expect(cardNames()).toEqual(["Beta", "Alpha", "Gamma"]);
  });

  it("filters by access policy and clears the filters", async () => {
    renderPage();
    await screen.findByText("Beta");
    const access = screen.getByDisplayValue("All Policies");

    await userEvent.selectOptions(access, "admin_only");
    expect(cardNames()).toEqual(["Alpha"]);

    await userEvent.selectOptions(access, "selected_roles");
    expect(
      screen.getByText("No collections match your filters."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Create New Collection")).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    expect(access).toHaveValue("all");
    expect(cardNames()).toEqual(["Beta", "Alpha", "Gamma"]);
  });

  it("sends the debounced name search to the server", async () => {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.type(
      screen.getByPlaceholderText("Filter by name…"),
      "zeta",
    );
    await waitFor(() =>
      expect(mockApi.listCollections).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: "zeta", offset: 0 }),
      ),
    );
  });
});

describe("CollectionsPage create", () => {
  async function openCreateFromCard() {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(screen.getByText("Create New Collection"));
  }

  it("creates a dynamic collection, reports it, and opens it", async () => {
    mockApi.createCollection.mockResolvedValue(collection("col-new", "Rules"));
    await openCreateFromCard();

    await userEvent.type(
      screen.getByPlaceholderText("e.g. Engineering Handbook"),
      "  Rules  ",
    );
    await userEvent.click(
      screen.getByRole("checkbox", { name: /Dynamic collection/ }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText('Collection "Rules" created.'),
    ).toBeInTheDocument();
    expect(mockApi.createCollection).toHaveBeenCalledWith({
      name: "Rules",
      description: null,
      access_policy: "org_wide",
      is_dynamic: true,
      rule_schema: DEFAULT_FORM.rule_schema,
    });
    await waitFor(() =>
      expect(mockApi.getCollection).toHaveBeenCalledWith("col-new"),
    );
  });

  it("keeps the dialog open with the error and closes it on cancel", async () => {
    mockApi.createCollection.mockRejectedValue(new Error("name taken"));
    await openCreateFromCard();
    await userEvent.type(
      screen.getByPlaceholderText("e.g. Engineering Handbook"),
      "Dup",
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("name taken")).toBeInTheDocument();

    await userEvent.click(
      screen.getAllByRole("button", { name: "Cancel" })[0]!,
    );
    expect(
      screen.queryByPlaceholderText("e.g. Engineering Handbook"),
    ).not.toBeInTheDocument();
  });

  it("opens the dialog from the empty state", async () => {
    mockApi.listCollections.mockResolvedValue(listOf());
    renderPage();
    await screen.findByText("No collections yet.");
    const buttons = screen.getAllByRole("button", { name: /New Collection/ });
    await userEvent.click(buttons[buttons.length - 1]!);
    expect(
      screen.getByRole("heading", { name: "New Collection" }),
    ).toBeInTheDocument();
  });

  it("offers no create, edit, or delete controls to a viewer", async () => {
    mockAuth.role = "viewer";
    renderPage();
    await screen.findByText("Beta");
    expect(screen.queryByText("Create New Collection")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });
});

describe("CollectionsPage edit", () => {
  async function openEdit() {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]!);
    expect(
      screen.getByRole("heading", { name: "Edit Collection" }),
    ).toBeInTheDocument();
    // The edit button must not also select the card.
    expect(backdrop()).toBeNull();
  }

  it("updates a static collection without touching rules", async () => {
    mockApi.updateCollection.mockResolvedValue(collection("col-b", "Beta 2"));
    await openEdit();
    const name = screen.getByDisplayValue("Beta");
    await userEvent.clear(name);
    await userEvent.type(name, "Beta 2");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText('Collection "Beta 2" updated.'),
    ).toBeInTheDocument();
    expect(mockApi.updateCollection).toHaveBeenCalledWith("col-b", {
      name: "Beta 2",
      description: null,
      access_policy: "org_wide",
    });
    expect(mockApi.setCollectionRules).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("heading", { name: "Edit Collection" }),
    ).not.toBeInTheDocument();
  });

  it("also saves the rules of a dynamic collection", async () => {
    mockApi.updateCollection.mockResolvedValue(beta);
    mockApi.setCollectionRules.mockResolvedValue({});
    await openEdit();
    await userEvent.click(
      screen.getByRole("checkbox", { name: /Dynamic collection/ }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(mockApi.setCollectionRules).toHaveBeenCalledWith(
        "col-b",
        DEFAULT_FORM.rule_schema,
      ),
    );
  });

  it("shows the update error and closes on cancel", async () => {
    mockApi.updateCollection.mockRejectedValue(new Error("update failed"));
    await openEdit();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("update failed")).toBeInTheDocument();

    await userEvent.click(
      screen.getAllByRole("button", { name: "Cancel" })[0]!,
    );
    expect(
      screen.queryByRole("heading", { name: "Edit Collection" }),
    ).not.toBeInTheDocument();
  });

  it("opens the edit dialog from the drawer", async () => {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(cardHeading("Alpha"));
    await screen.findByRole("heading", { level: 3, name: "Drawer detail" });
    const edits = screen.getAllByRole("button", { name: "Edit" });
    // The drawer header button follows the card buttons in the document.
    await userEvent.click(edits[edits.length - 1]!);
    expect(screen.getByDisplayValue("Drawer detail")).toBeInTheDocument();
  });
});

describe("CollectionsPage selection and delete", () => {
  it("toggles the drawer by card, backdrop, and close button", async () => {
    renderPage();
    await screen.findByText("Beta");

    await userEvent.click(cardHeading("Alpha"));
    expect(backdrop()).not.toBeNull();
    await userEvent.click(cardHeading("Alpha"));
    expect(backdrop()).toBeNull();

    await userEvent.click(cardHeading("Alpha"));
    await userEvent.click(backdrop()!);
    expect(backdrop()).toBeNull();

    await userEvent.click(cardHeading("Alpha"));
    await userEvent.click(screen.getByRole("button", { name: "close" }));
    expect(backdrop()).toBeNull();
  });

  it("closes the drawer of a deleted collection", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi.deleteCollection.mockResolvedValue({});
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(cardHeading("Beta"));

    await userEvent.click(
      screen.getAllByRole("button", { name: "Delete" })[0]!,
    );

    expect(await screen.findByText("Collection deleted.")).toBeInTheDocument();
    expect(window.confirm).toHaveBeenCalledWith(
      'Delete collection "Beta"? Documents will not be deleted.',
    );
    expect(backdrop()).toBeNull();
  });

  it("shows a delete failure with its trace id", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi.deleteCollection.mockRejectedValue(httpError(500, "req-del"));
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(
      screen.getAllByRole("button", { name: "Delete" })[0]!,
    );
    expect(
      await screen.findByText("http 500 (Trace ID: req-del)"),
    ).toBeInTheDocument();
  });

  it("disables only the delete button of the collection being removed", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi.deleteCollection.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("Beta");
    const [first, second] = screen.getAllByRole("button", { name: "Delete" });
    await userEvent.click(first!);
    await waitFor(() => expect(first).toBeDisabled());
    expect(second).toBeEnabled();
  });
});

describe("useCollectionsPage handleEditSave", () => {
  it("ignores a save while no collection is being edited", async () => {
    const client = newClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useCollectionsPage(), { wrapper });

    act(() => result.current.handleEditSave(DEFAULT_FORM));
    act(() => result.current.setDialogMode("create"));
    act(() => result.current.handleEditSave(DEFAULT_FORM));

    expect(result.current.updateMutation.isIdle).toBe(true);
    expect(mockApi.updateCollection).not.toHaveBeenCalled();
  });
});
