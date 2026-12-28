import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminRolesPage } from "@/components/admin/AdminRolesPage";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import en from "@/i18n/messages/en.json";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  list: vi.fn(),
  catalog: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/roles", () => ({
  listRoles: () => m.list(),
  listPermissions: () => m.catalog(),
  createCustomRole: (payload: unknown) => m.create(payload),
  updateCustomRole: (id: string, payload: unknown) => m.update(id, payload),
  deleteCustomRole: (id: string) => m.remove(id),
}));

const builtin = {
  role: "viewer",
  label: "Viewer",
  description: "Reads documents",
  permissions: ["documents:view"],
  is_builtin: true,
};
const custom = {
  id: "c1",
  organization_id: "o",
  name: "Analyst",
  description: null,
  base_role: "viewer",
  permissions: ["documents:view", "chat:use"],
  created_by_id: "u",
  created_at: "x",
  updated_at: "x",
  is_builtin: false,
};
const catalog = [
  {
    permission: "documents:view",
    category: "documents",
    description: "View documents",
  },
  { permission: "chat:use", category: "chat_tools", description: null },
];

const box = (name: string) => screen.getByRole("checkbox", { name });
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  vi.clearAllMocks();
  m.permissions = new Set(["roles:view", "roles:manage"]);
  m.list.mockResolvedValue({
    builtin_roles: [builtin],
    custom_roles: [
      custom,
      { ...custom, id: "c2", name: "Guest", base_role: null },
    ],
  });
  m.catalog.mockResolvedValue({ items: catalog, total: 2 });
  for (const call of [m.create, m.update, m.remove]) {
    call.mockResolvedValue({});
  }
});

describe("role list", () => {
  it("asks for the permission and loads nothing without it", () => {
    m.permissions = new Set();
    renderWithProviders(<AdminRolesPage />);
    expect(screen.getByText(/You need the roles:view/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("says when the server denies, with the request ID", async () => {
    m.list.mockRejectedValue(apiError(403, "No", "req-9"));
    renderWithProviders(<AdminRolesPage />);
    expect(
      await screen.findByText(/do not have access to role management/),
    ).toBeInTheDocument();
    expect(screen.getByText("req-9")).toBeInTheDocument();
  });

  it("shows an error and loads both lists again on retry", async () => {
    m.catalog.mockRejectedValueOnce(apiError(500, "Broken"));
    renderWithProviders(<AdminRolesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Analyst")).toBeInTheDocument();
    expect(m.list).toHaveBeenCalledTimes(2);
    expect(m.catalog).toHaveBeenCalledTimes(2);
  });

  it("lists custom and built-in roles with their kind", async () => {
    renderWithProviders(<AdminRolesPage />);
    const row = (await screen.findByText("Analyst")).closest("tr")!;
    expect(
      within(row).getByText("Custom, based on viewer"),
    ).toBeInTheDocument();
    expect(within(row).getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Custom")).toBeInTheDocument();
    expect(screen.getByText("Built-in")).toBeInTheDocument();
    // The text comes from the message files, so it can be translated.
    expect(
      screen.getByText(en.adminRoles.builtInDescriptions.viewer),
    ).toBeInTheDocument();
    // Built-in roles cannot be edited or deleted here.
    expect(
      screen.getAllByRole("button", { name: /^Actions for/ }),
    ).toHaveLength(2);
  });

  it("keeps the texts of the server for a built-in role it does not know", async () => {
    m.list.mockResolvedValueOnce({
      custom_roles: [],
      builtin_roles: [
        { ...builtin, role: "site_guide", label: "Guide", description: "New" },
      ],
    });
    renderWithProviders(<AdminRolesPage />);
    expect(await screen.findByText("Guide")).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
  });

  it("sorts by the number of permissions", async () => {
    renderWithProviders(<AdminRolesPage />);
    await screen.findByText("Analyst");
    press("Permissions");
    expect(
      within(screen.getAllByRole("row")[1]).getByText("Viewer"),
    ).toBeInTheDocument();
  });

  it("has no actions for people who may only look", async () => {
    m.permissions = new Set(["roles:view"]);
    renderWithProviders(<AdminRolesPage />);
    await screen.findByText("Analyst");
    expect(screen.queryByRole("button", { name: "Create role" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });

  it("opens a role read-only, grouped by area", async () => {
    renderWithProviders(<AdminRolesPage />);
    fireEvent.click(await screen.findByText("Viewer"));
    const drawer = screen.getByRole("dialog", { name: "Viewer" });
    expect(within(drawer).getByText("Chat Tools")).toBeInTheDocument();
    expect(box("View documents")).toBeChecked();
    expect(box("View documents")).toBeDisabled();
    expect(box("chat:use")).not.toBeChecked();
    fireEvent.click(box("chat:use"));
    expect(box("chat:use")).not.toBeChecked();
    press("Close");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("stands an empty answer", async () => {
    m.list.mockResolvedValue({});
    m.catalog.mockResolvedValue({});
    renderWithProviders(<AdminRolesPage />);
    expect(await screen.findByText("No roles")).toBeInTheDocument();
    press("Create role");
    expect(screen.getAllByRole("option")).toHaveLength(1);
  });
});

describe("role form", () => {
  it("creates a role with trimmed values", async () => {
    renderWithProviders(<AdminRolesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Create role" }));
    const drawer = screen.getByRole("dialog");
    const save = within(drawer).getByRole("button", { name: "Create role" });
    expect(save).toBeDisabled();
    type(/^Name/, " Auditor ");
    type(/^Description/, " Reads logs ");
    type(/^Based on role/, "viewer");
    fireEvent.click(box("View documents"));
    fireEvent.click(box("chat:use"));
    fireEvent.click(box("View documents"));
    fireEvent.click(save);
    await waitFor(() =>
      expect(m.create).toHaveBeenCalledWith({
        name: "Auditor",
        description: "Reads logs",
        base_role: "viewer",
        permissions: ["chat:use"],
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(m.list).toHaveBeenCalledTimes(2);
  });

  it("shows that it saves, and the error", async () => {
    let fail: (error: unknown) => void = () => undefined;
    m.create.mockReturnValue(new Promise((_, reject) => (fail = reject)));
    renderWithProviders(<AdminRolesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Create role" }));
    type(/^Name/, "Auditor");
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(
      await screen.findByRole("button", { name: /Saving/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    fail(apiError(409, "Name is taken"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Name is taken");
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("edits a role and stays quiet when the sign-in check is cancelled", async () => {
    m.update.mockRejectedValueOnce(new StepUpCancelledError());
    renderWithProviders(<AdminRolesPage />);
    await chooseRowAction("Edit", "Guest");
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Guest");
    press("Save changes");
    await waitFor(() => expect(m.update).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save changes" }),
      ).toBeEnabled(),
    );
    press("Save changes");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(m.update).toHaveBeenLastCalledWith("c2", {
      name: "Guest",
      description: null,
      base_role: null,
      permissions: ["documents:view", "chat:use"],
    });
  });
});

describe("deleting a role", () => {
  it("needs the typed name, because it cannot be undone", async () => {
    renderWithProviders(<AdminRolesPage />);
    await chooseRowAction("Delete", "Analyst");
    expect(screen.getByRole("button", { name: "Delete role" })).toBeDisabled();
    type(/Type/, "Analyst");
    press("Delete role");
    await waitFor(() => expect(m.remove).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps the dialog with the error, but not for a cancelled check", async () => {
    m.remove
      .mockRejectedValueOnce(new StepUpCancelledError())
      .mockRejectedValueOnce(apiError(500, "Still in use"));
    renderWithProviders(<AdminRolesPage />);
    await chooseRowAction("Delete", "Analyst");
    type(/Type/, "Analyst");
    press("Delete role");
    await waitFor(() => expect(m.remove).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Delete role" })).toBeEnabled(),
    );
    press("Delete role");
    expect(await screen.findByRole("alert")).toHaveTextContent("Still in use");
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
