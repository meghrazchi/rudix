import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AccessSection } from "@/components/admin/permissions/AccessSection";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  getRoleMatrix: vi.fn(),
  updateRolePermissions: vi.fn(),
  listResourceGrants: vi.fn(),
  listResourceDenies: vi.fn(),
  createResourceGrant: vi.fn(),
  createResourceDeny: vi.fn(),
  revokeResourceGrant: vi.fn(),
  revokeResourceDeny: vi.fn(),
  listConflicts: vi.fn(),
  getConflict: vi.fn(),
  scanForConflicts: vi.fn(),
  updateConflictStatus: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/permissions", () => ({
  getRoleMatrix: () => m.getRoleMatrix(),
  updateRolePermissions: (...args: unknown[]) =>
    m.updateRolePermissions(...args),
  listResourceGrants: (params: unknown) => m.listResourceGrants(params),
  listResourceDenies: (params: unknown) => m.listResourceDenies(params),
  createResourceGrant: (request: unknown) => m.createResourceGrant(request),
  createResourceDeny: (request: unknown) => m.createResourceDeny(request),
  revokeResourceGrant: (id: string) => m.revokeResourceGrant(id),
  revokeResourceDeny: (id: string) => m.revokeResourceDeny(id),
}));
vi.mock("@/lib/api/team", () => ({
  listTeamMembers: async () => ({
    items: [{ user_id: "u1", name: "Ada", email: "a@x.test" }],
  }),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: async () => ({
    items: [
      { user_id: "u1", display_name: "Ada", email: "a@x.test", role: "member" },
    ],
  }),
}));
vi.mock("@/lib/api/documents", () => ({
  listDocuments: async () => ({
    items: [{ document_id: "doc-9", filename: "Plan.pdf" }],
  }),
}));
vi.mock("@/lib/api/conflicts", () => ({
  listConflicts: (params: unknown) => m.listConflicts(params),
  getConflict: (id: string) => m.getConflict(id),
  scanForConflicts: () => m.scanForConflicts(),
  updateConflictStatus: (...args: unknown[]) => m.updateConflictStatus(...args),
}));

const role = (
  name: string,
  permissions: string[],
  overridden: string[] = [],
) => ({
  role: name.toLowerCase(),
  label: name,
  description: `${name} role`,
  is_builtin: true,
  permissions,
  overridden_permissions: overridden,
});
const rule = (over: Record<string, unknown> = {}) => ({
  id: "r1",
  principal_type: "team",
  principal_value: "finance",
  resource_type: "collection",
  resource_id: null,
  action: "manage",
  status: "active",
  expires_at: null,
  reason: null,
  ...over,
});
const conflict = (over: Record<string, unknown> = {}) => ({
  id: "x1",
  subject_value: "finance",
  resource_type: "document",
  resource_id: "doc-1",
  action: "view",
  conflict_type: "grant_deny_overlap",
  severity: "security_risk",
  status: "open",
  detected_at: "2026-06-18T00:00:00Z",
  conflict_summary: "Allowed and blocked",
  grant_id: "g1",
  deny_id: "d1",
  remediation: ["Remove one of the rules"],
  ...over,
});
const listOf = (items: unknown[], total = items.length) => ({
  items,
  total,
  page: 1,
  page_size: 50,
});

const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  for (const value of Object.values(m)) {
    if (typeof value === "function") value.mockReset().mockResolvedValue({});
  }
  m.permissions = new Set(["roles:view", "roles:manage"]);
  m.getRoleMatrix.mockResolvedValue({
    roles: [
      role("Owner", ["team:view", "team:manage"]),
      role("Member", ["team:view"], ["team:view"]),
    ],
    all_permissions: ["team:view", "team:manage"],
  });
  m.listResourceGrants.mockResolvedValue(listOf([rule()]));
  m.listResourceDenies.mockResolvedValue(listOf([rule()]));
  m.listConflicts.mockResolvedValue(listOf([conflict()]));
  m.getConflict.mockResolvedValue(conflict());
});

it("asks for roles:view before anything loads", () => {
  m.permissions = new Set();
  renderWithProviders(<AccessSection kind="matrix" />);
  expect(screen.getByText(/You need the roles:view/)).toBeInTheDocument();
  expect(m.getRoleMatrix).not.toHaveBeenCalled();
});

describe("comparing roles", () => {
  it("marks held, changed and missing permissions", async () => {
    renderWithProviders(<AccessSection kind="matrix" />);
    const row = (await screen.findByText("team:view")).closest("tr")!;
    expect(within(row).getByTitle("Granted")).toBeInTheDocument();
    expect(
      within(row).getByTitle("Granted (overridden from default)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Not granted")).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: "Team" })).toBeInTheDocument();
  });

  it("cannot be edited without roles:manage", async () => {
    m.permissions = new Set(["roles:view"]);
    renderWithProviders(<AccessSection kind="matrix" />);
    await screen.findByText("team:view");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows states: forbidden, error with retry, empty", async () => {
    m.getRoleMatrix.mockRejectedValue(apiError(403, "No", "req-42"));
    const first = renderWithProviders(<AccessSection kind="matrix" />);
    expect(await screen.findByText("req-42")).toBeInTheDocument();
    first.unmount();

    m.getRoleMatrix
      .mockReset()
      .mockRejectedValueOnce(apiError(500, "Matrix is down"))
      .mockResolvedValue({});
    renderWithProviders(<AccessSection kind="matrix" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No roles to compare")).toBeInTheDocument();
  });

  it("saves the changed set of a role", async () => {
    renderWithProviders(<AccessSection kind="matrix" />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit Member" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "team:view" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "team:manage" }));
    press("Save changes");
    await closed();
    expect(m.updateRolePermissions).toHaveBeenCalledWith("member", [
      "team:manage",
    ]);
    expect(m.getRoleMatrix).toHaveBeenCalledTimes(2);
  });

  it("asks once more before the owner role changes", async () => {
    m.updateRolePermissions
      .mockRejectedValueOnce(apiError(500, "Not saved"))
      .mockRejectedValueOnce(new StepUpCancelledError());
    renderWithProviders(<AccessSection kind="matrix" />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit Owner" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "team:manage" }));
    press("Save changes");
    expect(
      screen.getByText(/This affects all organization owners/),
    ).toBeInTheDocument();
    press("Cancel");
    expect(m.updateRolePermissions).not.toHaveBeenCalled();
    // The unsaved choice is still there.
    expect(
      screen.getByRole("checkbox", { name: "team:manage" }),
    ).not.toBeChecked();

    press("Save changes");
    press("Confirm change");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not saved");
    press("Save changes");
    press("Confirm change");
    expect(
      await screen.findByRole("button", { name: "Save changes" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    press("Cancel");
    await closed();
  });
});

describe("rules for single resources", () => {
  it("lists rules in words, with unknown values as they are", async () => {
    m.listResourceGrants.mockResolvedValue(
      listOf([
        rule({ reason: "Audit", expires_at: "2020-01-01T00:00:00Z" }),
        rule({
          id: "r2",
          principal_type: "robot",
          principal_value: "bot",
          resource_type: "planet",
          resource_id: "mars",
          action: "visit",
          status: "paused",
        }),
        rule({ id: "r3", principal_value: "old", status: "revoked" }),
      ]),
    );
    renderWithProviders(<AccessSection kind="grant" />);
    const known = (await screen.findByText("finance")).closest("tr")!;
    for (const text of ["Team", "Manage", "Collection", "All", "Audit"]) {
      expect(within(known).getByText(text)).toBeInTheDocument();
    }
    expect(within(known).getByText(/Expires/)).toBeInTheDocument();
    const unknown = screen.getByText("bot").closest("tr")!;
    for (const text of ["robot", "planet", "mars", "visit", "paused"]) {
      expect(within(unknown).getByText(text)).toBeInTheDocument();
    }
    // Only an active rule can be removed.
    expect(screen.getAllByRole("button", { name: /Remove rule/ })).toHaveLength(
      1,
    );
  });

  it("says which active rules have no effect, and names people", async () => {
    m.listResourceGrants.mockResolvedValue(
      listOf([
        rule({ not_applied_reason: "principal_not_supported" }),
        rule({
          id: "r2",
          principal_type: "user",
          principal_value: "u-1",
          principal_label: "ana@example.com",
        }),
        rule({
          id: "r3",
          principal_value: "old",
          status: "revoked",
          not_applied_reason: "role_not_found",
        }),
      ]),
    );
    renderWithProviders(<AccessSection kind="grant" />);
    expect(await screen.findByText("ana@example.com")).toBeInTheDocument();
    expect(screen.getAllByText(/Not applied/)).toHaveLength(1);
    expect(
      screen.getByText(/Teams and groups are not supported/),
    ).toBeInTheDocument();
  });

  it("offers only what a new rule can do", async () => {
    renderWithProviders(<AccessSection kind="deny" />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Add block rule" }),
    );
    const options = (label: RegExp) =>
      within(within(screen.getByRole("dialog")).getByLabelText(label))
        .getAllByRole("option")
        .map((option) => option.getAttribute("value"));
    expect(options(/^Who/)).toEqual(["user", "role"]);
    expect(options(/^What/)).toEqual([
      "",
      "document",
      "collection",
      "connector",
    ]);
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.change(dialog.getByLabelText(/^What/), {
      target: { value: "document" },
    });
    fireEvent.change(dialog.getByLabelText(/^Action/), {
      target: { value: "manage" },
    });
    fireEvent.change(dialog.getByLabelText(/^What/), {
      target: { value: "connector" },
    });
    expect(options(/^Action/)).toEqual(["read_only"]);
    expect(dialog.getByLabelText(/^Action/)).toHaveValue("read_only");
  });

  it("filters, starts with active rules and turns pages", async () => {
    m.listResourceDenies.mockResolvedValue(listOf([rule()], 120));
    renderWithProviders(<AccessSection kind="deny" />);
    await screen.findByText("finance");
    expect(m.listResourceDenies).toHaveBeenLastCalledWith({
      resource_type: undefined,
      status: "active",
      page: 1,
    });
    press(/next/i);
    await waitFor(() =>
      expect(m.listResourceDenies).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
      ),
    );
    type(/^Resource/, "document");
    await waitFor(() =>
      expect(m.listResourceDenies).toHaveBeenLastCalledWith({
        resource_type: "document",
        status: "active",
        page: 1,
      }),
    );
    type(/^Status/, "");
    await waitFor(() =>
      expect(m.listResourceDenies).toHaveBeenLastCalledWith({
        resource_type: "document",
        status: undefined,
        page: 1,
      }),
    );
  });

  it("shows an error with retry, and no actions for readers", async () => {
    m.permissions = new Set(["roles:view"]);
    m.listResourceGrants.mockRejectedValueOnce(apiError(500, "Rules are down"));
    renderWithProviders(<AccessSection kind="grant" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await screen.findByText("finance");
    expect(screen.queryByRole("button", { name: "Add allow rule" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove rule/ })).toBeNull();
  });

  it("adds an allow rule with trimmed values", async () => {
    renderWithProviders(<AccessSection kind="grant" />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Add allow rule" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    const add = dialog.getByRole("button", { name: "Add allow rule" });
    expect(add).toBeDisabled();
    const change = (label: RegExp, value: string) =>
      fireEvent.change(dialog.getByLabelText(label), { target: { value } });
    change(/^Who/, "role");
    await dialog.findByRole("option", { name: "Member" });
    change(/^Role/, "member");
    change(/^What/, "document");
    change(/^Action/, "export");
    fireEvent.focus(dialog.getByLabelText(/^Which one/));
    fireEvent.mouseDown(
      await dialog.findByRole("option", { name: "Plan.pdf" }),
    );
    change(/^Reason/, " Year end ");
    fireEvent.click(add);
    await closed();
    expect(m.createResourceGrant).toHaveBeenCalledWith({
      principal_type: "role",
      principal_value: "member",
      resource_type: "document",
      resource_id: "doc-9",
      action: "export",
      reason: "Year end",
    });
    expect(m.listResourceGrants).toHaveBeenCalledTimes(2);
  });

  it("keeps the form open with the error of a block rule", async () => {
    m.createResourceDeny.mockRejectedValue(apiError(400, "Unknown person"));
    renderWithProviders(<AccessSection kind="deny" />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Add block rule" }),
    );
    type(/^What/, "document");
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Unknown person",
    );
    expect(m.createResourceDeny).toHaveBeenCalledWith(
      expect.objectContaining({ resource_id: null, reason: null }),
    );
    press("Cancel");
    await closed();
  });

  it("names the person of a rule, and lets one be picked", async () => {
    m.listResourceDenies.mockResolvedValue(
      listOf([rule({ principal_type: "user", principal_value: "u1" })]),
    );
    renderWithProviders(<AccessSection kind="deny" />);
    expect(await screen.findByText("Ada")).toBeInTheDocument();
    press("Add block rule");
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.focus(dialog.getByLabelText(/^Person/));
    fireEvent.mouseDown(await dialog.findByRole("option", { name: /Ada/ }));
    const what = dialog.getByLabelText(/^What/);
    fireEvent.change(what, { target: { value: "document" } });
    fireEvent.focus(dialog.getByLabelText(/^Which one/));
    fireEvent.mouseDown(
      await dialog.findByRole("option", { name: "Plan.pdf" }),
    );
    fireEvent.click(dialog.getByRole("button", { name: "Add block rule" }));
    await closed();
    expect(m.createResourceDeny).toHaveBeenCalledWith(
      expect.objectContaining({
        principal_type: "user",
        principal_value: "u1",
        resource_id: "doc-9",
      }),
    );
  });

  it("warns that removing a block rule gives access back", async () => {
    renderWithProviders(<AccessSection kind="deny" />);
    await screen.findByText("finance");
    press(/Remove rule/);
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/This gives access back/)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: "Remove rule" }));
    await closed();
    expect(m.revokeResourceDeny).toHaveBeenCalledWith("r1");
  });

  it("shows a failed removal and lets the person back out", async () => {
    m.revokeResourceGrant.mockRejectedValue(apiError(500, "Not removed"));
    renderWithProviders(<AccessSection kind="grant" />);
    await screen.findByText("finance");
    press(/Remove rule/);
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/loses this access at once/)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: "Remove rule" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not removed");
    press("Cancel");
    await closed();
  });
});

describe("conflicts", () => {
  it("says who may see them", async () => {
    m.listConflicts.mockRejectedValue(apiError(403, "No"));
    renderWithProviders(<AccessSection kind="conflicts" />);
    expect(
      await screen.findByText("You need security_center:view permission."),
    ).toBeInTheDocument();
  });

  it("lists, filters and tells how many are shown", async () => {
    m.listConflicts.mockResolvedValue(
      listOf([conflict(), conflict({ id: "x2", severity: "info" })], 80),
    );
    renderWithProviders(<AccessSection kind="conflicts" />);
    expect(await screen.findByText("Showing 2 of 80")).toBeInTheDocument();
    expect(screen.getAllByText("Grant deny overlap")).toHaveLength(2);
    type(/^Status/, "open");
    type(/^Severity/, "info");
    press("Filters");
    type(/^Resource/, "document");
    await waitFor(() =>
      expect(m.listConflicts).toHaveBeenLastCalledWith({
        severity: "info",
        status: "open",
        resource_type: "document",
      }),
    );
    type(/^Status/, "");
    type(/^Severity/, "");
    type(/^Resource/, "");
    await waitFor(() =>
      expect(m.listConflicts).toHaveBeenCalledWith({
        severity: undefined,
        status: undefined,
        resource_type: undefined,
      }),
    );
  });

  it("scans, reports the result and any failure", async () => {
    m.listConflicts.mockResolvedValue(listOf([]));
    m.scanForConflicts
      .mockResolvedValueOnce({ conflicts_detected: 3, conflicts_created: 1 })
      .mockRejectedValueOnce(apiError(500, "Scan failed"));
    renderWithProviders(<AccessSection kind="conflicts" />);
    expect(await screen.findByText("No conflicts found")).toBeInTheDocument();
    press("Run scan");
    expect(
      await screen.findByText(/3 conflicts detected, 1 new/),
    ).toBeInTheDocument();
    press("Dismiss");
    await waitFor(() =>
      expect(screen.queryByText(/3 conflicts detected/)).toBeNull(),
    );
    press("Run scan");
    expect(await screen.findByText("Scan failed")).toBeInTheDocument();
    press("Dismiss");
    await waitFor(() => expect(screen.queryByText("Scan failed")).toBeNull());
  });

  it("shows an error with retry and hides the scan from readers", async () => {
    m.permissions = new Set(["roles:view"]);
    m.listConflicts.mockRejectedValueOnce(apiError(500, "Conflicts are down"));
    renderWithProviders(<AccessSection kind="conflicts" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    fireEvent.click(await screen.findByText("Grant deny overlap"));
    expect(await screen.findByText("Allowed and blocked")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run scan" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark resolved" })).toBeNull();
  });

  it("explains one conflict and changes its status with a note", async () => {
    renderWithProviders(<AccessSection kind="conflicts" />);
    fireEvent.click(await screen.findByText("Grant deny overlap"));
    expect(
      await screen.findByText("Remove one of the rules"),
    ).toBeInTheDocument();
    expect(screen.getByText("Document: doc-1")).toBeInTheDocument();
    expect(screen.getByText("g1")).toBeInTheDocument();
    expect(screen.getByText("d1")).toBeInTheDocument();
    type(/^Note/, "Checked");
    press("Mark resolved");
    await closed();
    expect(m.updateConflictStatus).toHaveBeenCalledWith("x1", {
      status: "resolved",
      resolution_note: "Checked",
    });
  });

  it("offers the steps that fit the status and shows a failed change", async () => {
    m.updateConflictStatus
      .mockRejectedValueOnce(apiError(500, "Not saved"))
      .mockResolvedValue({});
    const open = async () =>
      fireEvent.click((await screen.findAllByText("Grant deny overlap"))[0]);
    renderWithProviders(<AccessSection kind="conflicts" />);
    await open();
    fireEvent.click(
      await screen.findByRole("button", { name: "Mark investigating" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Not saved");
    press("Dismiss");
    await closed();
    expect(m.updateConflictStatus).toHaveBeenLastCalledWith("x1", {
      status: "dismissed",
      resolution_note: null,
    });
  });

  it("handles a closed conflict without details, and a failed load", async () => {
    m.getConflict.mockRejectedValueOnce(apiError(500, "Detail is down"));
    m.getConflict.mockResolvedValue(
      conflict({
        status: "resolved",
        conflict_summary: null,
        resource_id: null,
        grant_id: null,
        deny_id: null,
        remediation: [],
      }),
    );
    renderWithProviders(<AccessSection kind="conflicts" />);
    fireEvent.click(await screen.findByText("Grant deny overlap"));
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No summary available")).toBeInTheDocument();
    expect(screen.getByText("Document: All")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark resolved" })).toBeNull();
    press("Close");
    await closed();
  });

  it("does not offer 'investigating' twice", async () => {
    m.getConflict.mockResolvedValue(conflict({ status: "investigating" }));
    renderWithProviders(<AccessSection kind="conflicts" />);
    fireEvent.click(await screen.findByText("Grant deny overlap"));
    await screen.findByRole("button", { name: "Mark resolved" });
    expect(
      screen.queryByRole("button", { name: "Mark investigating" }),
    ).toBeNull();
  });
});
