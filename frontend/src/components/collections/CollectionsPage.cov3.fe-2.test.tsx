import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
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
  is_dynamic: true,
  description: "By rules",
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

function nameButton(name: string) {
  return screen.getByRole("button", { name });
}

function rowNames() {
  return screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("button")[0]!.textContent);
}

function drawer() {
  return screen.queryByRole("dialog");
}

/** Opens the menu of a collection and picks an action. */
async function pick(collection: string, action: string) {
  await userEvent.click(
    screen.getByRole("button", { name: `Actions for ${collection}` }),
  );
  await userEvent.click(screen.getByRole("button", { name: action }));
}

async function confirmDelete() {
  const dialog = screen.getByRole("dialog", { name: /Delete/ });
  await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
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
    expect(rowNames()).toEqual(["Beta", "Alpha", "Gamma"]);
    // Rows fall back to the owner id when there is no email.
    expect(screen.getByText("owner-id-1")).toBeInTheDocument();

    expect(screen.getByText("Filled by rules · By rules")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Filters" }));
    const sort = screen.getByLabelText("Sort");
    await userEvent.selectOptions(sort, "name");
    expect(rowNames()).toEqual(["Alpha", "Beta", "Gamma"]);
    await userEvent.selectOptions(sort, "docs");
    expect(rowNames()).toEqual(["Beta", "Alpha", "Gamma"]);
  });

  it("filters by access policy and clears the filters", async () => {
    renderPage();
    await screen.findByText("Beta");
    const access = screen.getByDisplayValue("All Policies");

    await userEvent.selectOptions(access, "admin_only");
    expect(rowNames()).toEqual(["Alpha"]);

    await userEvent.selectOptions(access, "selected_roles");
    expect(
      screen.getByText("No collections match your filters."),
    ).toBeInTheDocument();

    // One in the bar, one as the next step of the empty result.
    const clear = screen.getAllByRole("button", { name: "Clear filters" });
    expect(clear).toHaveLength(2);
    await userEvent.click(clear[1]!);
    expect(access).toHaveValue("all");
    expect(rowNames()).toEqual(["Beta", "Alpha", "Gamma"]);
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
  async function openCreate() {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(
      screen.getByRole("button", { name: "New Collection" }),
    );
  }

  it("creates a dynamic collection, reports it, and opens it", async () => {
    mockApi.createCollection.mockResolvedValue(collection("col-new", "Rules"));
    await openCreate();

    await userEvent.type(
      screen.getByPlaceholderText("e.g. Engineering Handbook"),
      "  Rules  ",
    );
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Fill by rules" }),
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
    await openCreate();
    await userEvent.type(
      screen.getByPlaceholderText("e.g. Engineering Handbook"),
      "Dup",
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("name taken")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByPlaceholderText("e.g. Engineering Handbook"),
    ).not.toBeInTheDocument();
  });

  it("opens the dialog from the empty state", async () => {
    mockApi.listCollections.mockResolvedValue(listOf());
    renderPage();
    await screen.findByText("No collections yet.");
    // The only button: the page header leaves it to the empty state.
    await userEvent.click(
      screen.getByRole("button", { name: "New Collection" }),
    );
    expect(
      screen.getByRole("heading", { name: "New Collection" }),
    ).toBeInTheDocument();
  });

  it("offers no create, edit, or delete controls to a viewer", async () => {
    mockAuth.role = "viewer";
    renderPage();
    await screen.findByText("Beta");
    expect(screen.queryByRole("button", { name: "New Collection" })).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Beta" }),
    );
    expect(screen.getByRole("link", { name: "Ask in Chat" })).toHaveAttribute(
      "href",
      "/chat?collection_id=col-b",
    );
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });
});

describe("CollectionsPage edit", () => {
  async function openEdit() {
    renderPage();
    await screen.findByText("Beta");
    await pick("Beta", "Edit");
    expect(
      screen.getByRole("heading", { name: "Edit Collection" }),
    ).toBeInTheDocument();
    // Editing must not also open the drawer.
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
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
      screen.getByRole("checkbox", { name: "Fill by rules" }),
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

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByRole("heading", { name: "Edit Collection" }),
    ).not.toBeInTheDocument();
  });

  it("opens the edit dialog from the drawer", async () => {
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(nameButton("Alpha"));
    await screen.findByRole("heading", { level: 2, name: "Drawer detail" });
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByDisplayValue("Drawer detail")).toBeInTheDocument();
    // Escape closes the form and leaves the drawer open.
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByDisplayValue("Drawer detail")).toBeNull();
    expect(drawer()).not.toBeNull();
  });
});

describe("CollectionsPage selection and delete", () => {
  it("opens the drawer by name or menu and closes it again", async () => {
    renderPage();
    await screen.findByText("Beta");

    await userEvent.click(nameButton("Alpha"));
    expect(drawer()).not.toBeNull();
    await userEvent.click(screen.getByTestId("overlay-backdrop"));
    expect(drawer()).toBeNull();

    await pick("Alpha", "Details");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(drawer()).toBeNull();
  });

  it("closes the drawer of a deleted collection", async () => {
    mockApi.deleteCollection.mockResolvedValue({});
    renderPage();
    await screen.findByText("Beta");
    await userEvent.click(nameButton("Beta"));
    await pick("Beta", "Delete");
    expect(
      screen.getByText(
        'Delete collection "Beta"? Documents will not be deleted.',
      ),
    ).toBeInTheDocument();
    await confirmDelete();

    expect(await screen.findByText("Collection deleted.")).toBeInTheDocument();
    expect(drawer()).toBeNull();
  });

  it("deletes nothing when the question is cancelled", async () => {
    renderPage();
    await screen.findByText("Beta");
    await pick("Beta", "Delete");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(drawer()).toBeNull();
    expect(mockApi.deleteCollection).not.toHaveBeenCalled();
  });

  it("shows a delete failure with its trace id", async () => {
    mockApi.deleteCollection.mockRejectedValue(httpError(500, "req-del"));
    renderPage();
    await screen.findByText("Beta");
    await pick("Beta", "Delete");
    await confirmDelete();
    expect(
      await screen.findByText("http 500 (Trace ID: req-del)"),
    ).toBeInTheDocument();
  });

  it("disables only the delete action of the collection being removed", async () => {
    mockApi.deleteCollection.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("Beta");
    await pick("Beta", "Delete");
    await confirmDelete();

    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Beta" }),
    );
    expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Alpha" }),
    );
    expect(screen.getByRole("button", { name: "Delete" })).toBeEnabled();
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
