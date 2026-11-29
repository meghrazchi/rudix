import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminRolesPage } from "@/components/admin/AdminRolesPage";
import { ApiClientError } from "@/lib/api/errors";
import { StepUpCancelledError } from "@/lib/auth/step-up";

const m = vi.hoisted(() => ({
  perms: new Set<string>(),
  list: vi.fn(),
  catalog: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  del: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (p: string) => m.perms.has(p),
  }),
}));
vi.mock("@/lib/api/roles", () => ({
  listRoles: () => m.list(),
  listPermissions: () => m.catalog(),
  createCustomRole: (p: unknown) => m.create(p),
  updateCustomRole: (id: string, p: unknown) => m.update(id, p),
  deleteCustomRole: (id: string) => m.del(id),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(fn: () => Promise<T>) => fn(),
    stepUpDialog: null,
  }),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

const builtin = (role: string, permissions: string[]) => ({
  role,
  label: role,
  description: "d",
  permissions,
  is_builtin: true,
});

const custom = (over: Record<string, unknown> = {}) => ({
  id: "c1",
  organization_id: "o",
  name: "Analyst",
  description: null,
  base_role: null,
  permissions: ["chat:use"],
  created_by_id: "u",
  created_at: "x",
  updated_at: "x",
  is_builtin: false,
  ...over,
});

const catalog = {
  items: [
    {
      permission: "documents:view",
      category: "documents",
      description: "View docs",
    },
    { permission: "chat:use", category: "chat_tools", description: null },
    {
      permission: "documents:edit",
      category: "documents",
      description: "Edit",
    },
  ],
  total: 3,
};

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminRolesPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.perms = new Set(["roles:view", "roles:manage"]);
  m.list.mockResolvedValue({
    builtin_roles: [
      builtin("owner", ["a", "b", "c", "d", "e", "f", "g"]),
      builtin("viewer", ["documents:view"]),
    ],
    custom_roles: [
      custom({
        permissions: ["a", "b", "c", "d", "e", "f"],
        base_role: "viewer",
        description: "Reads things",
      }),
    ],
  });
  m.catalog.mockResolvedValue(catalog);
});

describe("AdminRolesPage cov2", () => {
  it("shows a forbidden state without roles:view", () => {
    m.perms = new Set();
    renderPage();
    expect(
      screen.getByText(
        "You need the roles:view permission to access this page.",
      ),
    ).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows forbidden with request id when the API denies, and generic load errors", async () => {
    m.list.mockRejectedValue(apiError(403, "req-42"));
    const first = renderPage();
    await screen.findByText("You do not have access to role management.");
    expect(screen.getByText(/req-42/)).toBeInTheDocument();
    first.unmount();

    m.list.mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("shows loading, then truncates permission chips", async () => {
    renderPage();
    expect(screen.getByText(/loading/i)).toBeInTheDocument();
    await screen.findByText("Analyst");
    expect(screen.getAllByText("+2 more")).toHaveLength(1);
    expect(screen.getByText("+1 more")).toBeInTheDocument();
    expect(screen.getByText("Based on viewer")).toBeInTheDocument();
    expect(screen.getByText("Reads things")).toBeInTheDocument();
  });

  it("falls back to empty role lists when the API returns nothing", async () => {
    m.list.mockResolvedValue(null);
    m.catalog.mockResolvedValue(null);
    renderPage();
    await screen.findByText(/No custom roles yet\./);
  });

  it("hides management actions without roles:manage", async () => {
    m.perms = new Set(["roles:view"]);
    renderPage();
    await screen.findByText("Analyst");
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Create role" })).toBeNull();
    m.list.mockResolvedValue({ builtin_roles: [], custom_roles: [] });
  });

  it("empty state offers create when allowed and hides it otherwise", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({ builtin_roles: [], custom_roles: [] });
    const first = renderPage();
    await screen.findByText(/No custom roles yet\./);
    await user.click(screen.getByRole("button", { name: "Create one" }));
    expect(screen.getByText("Create Custom Role")).toBeInTheDocument();
    first.unmount();

    m.perms = new Set(["roles:view"]);
    renderPage();
    await screen.findByText(/No custom roles yet\./);
    expect(screen.queryByRole("button", { name: "Create one" })).toBeNull();
  });

  it("views built-in permissions read-only grouped by category and closes", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Analyst");
    await user.click(
      screen.getAllByRole("button", { name: "View permissions" })[1],
    );
    expect(screen.getByText("Chat Tools")).toBeInTheDocument();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(3);
    for (const b of boxes) expect(b).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: /View docs/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Edit/ })).not.toBeChecked();
    fireEvent.click(boxes[0]);
    expect(boxes[0]).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Chat Tools")).toBeNull();
  });

  it("creates a role with trimmed fields, toggles and handles errors", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create role" }),
    );
    const submit = screen.getByRole("button", { name: "Create role" });
    expect(submit).toBeDisabled();
    await user.type(
      screen.getByPlaceholderText("e.g. Read-only analyst"),
      "  New  ",
    );
    await user.type(
      screen.getByPlaceholderText("Optional description"),
      " desc ",
    );
    await user.selectOptions(screen.getByRole("combobox"), "viewer");
    const view = screen.getByRole("checkbox", { name: /View docs/ });
    await user.click(view);
    await user.click(view);
    await user.click(view);
    m.create.mockRejectedValueOnce(apiError(409));
    await user.click(submit);
    expect(await screen.findByText("user-409")).toBeInTheDocument();
    m.create.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(submit);
    await waitFor(() => expect(m.create).toHaveBeenCalledTimes(2));
    m.create.mockResolvedValueOnce(custom());
    await user.click(submit);
    await waitFor(() =>
      expect(m.create).toHaveBeenLastCalledWith({
        name: "New",
        description: "desc",
        base_role: "viewer",
        permissions: ["documents:view"],
      }),
    );
    await waitFor(() =>
      expect(screen.queryByText("Create Custom Role")).toBeNull(),
    );
  });

  it("closes the create panel via cancel", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create role" }),
    );
    await user.click(screen.getAllByRole("button", { name: "Cancel" })[0]);
    expect(screen.queryByText("Create Custom Role")).toBeNull();
  });

  it("shows the saving label and can be cancelled when idle", async () => {
    const user = userEvent.setup();
    m.create.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create role" }),
    );
    await user.type(screen.getByPlaceholderText("e.g. Read-only analyst"), "X");
    await user.click(screen.getByRole("button", { name: "Create role" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
    expect(screen.getAllByRole("button", { name: "Cancel" })[0]).toBeDisabled();
  });

  it("edits an existing role, keeping null fields when blank", async () => {
    const user = userEvent.setup();
    m.update.mockResolvedValue(custom());
    renderPage();
    await screen.findByText("Analyst");
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit Custom Role")).toBeInTheDocument();
    const desc = screen.getByPlaceholderText("Optional description");
    await user.clear(desc);
    await user.selectOptions(screen.getByRole("combobox"), "");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(m.update).toHaveBeenCalledWith("c1", {
        name: "Analyst",
        description: null,
        base_role: null,
        permissions: ["a", "b", "c", "d", "e", "f"],
      }),
    );
  });

  it("surfaces update errors and ignores step-up cancellation", async () => {
    const user = userEvent.setup();
    m.update.mockRejectedValueOnce(apiError(422));
    renderPage();
    await screen.findByText("Analyst");
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("user-422")).toBeInTheDocument();
    m.update.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(m.update).toHaveBeenCalledTimes(2));
    await user.click(screen.getAllByRole("button", { name: "Close" })[0]);
    expect(screen.queryByText("Edit Custom Role")).toBeNull();
  });

  it("confirms deletes, handles failures and cancellation", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Analyst");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Delete “Analyst”?")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Delete" }));
    dialog = screen.getByRole("dialog");
    m.del.mockRejectedValueOnce(apiError(500));
    await user.click(
      within(dialog).getByRole("button", { name: "Delete role" }),
    );
    expect(await within(dialog).findByText("user-500")).toBeInTheDocument();
    m.del.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(
      within(dialog).getByRole("button", { name: "Delete role" }),
    );
    await waitFor(() => expect(m.del).toHaveBeenCalledTimes(2));
    m.del.mockReturnValueOnce(new Promise(() => {}));
    await user.click(
      within(dialog).getByRole("button", { name: "Delete role" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Deleting…" }),
    ).toBeDisabled();
  });

  it("closes the dialog after a successful delete", async () => {
    const user = userEvent.setup();
    m.del.mockResolvedValue(undefined);
    renderPage();
    await screen.findByText("Analyst");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(screen.getByRole("button", { name: "Delete role" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
