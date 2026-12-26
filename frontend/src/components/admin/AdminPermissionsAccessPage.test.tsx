import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminPermissionsAccessPage } from "@/components/admin/AdminPermissionsAccessPage";
import { apiError } from "@/test/api-error";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  summary: vi.fn(),
  charts: vi.fn(),
  rows: vi.fn(),
  exportReport: vi.fn(),
  revoke: vi.fn(),
  setStatus: vi.fn(),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/permissions-access", () => ({
  getPermissionsAccessSummary: () => m.summary(),
  getPermissionsAccessCharts: () => m.charts(),
  listPermissionsAccessRows: (query: unknown) => m.rows(query),
  exportPermissionsAccessReport: (query: unknown) => m.exportReport(query),
}));
vi.mock("@/lib/api/permissions", () => ({
  revokeResourceGrant: (id: string) => m.revoke(id),
}));
vi.mock("@/lib/api/conflicts", () => ({
  updateConflictStatus: (...args: unknown[]) => m.setStatus(...args),
}));

const summary = {
  total_users: 41,
  admin_users: 3,
  external_users: 5,
  external_users_is_heuristic: true,
  broad_access_users: 2,
  permission_conflicts_open: 0,
  orphaned_grants: 0,
  expired_active_grants: 0,
  connector_acl_mismatches: 0,
  resources_without_owner: 7,
  unauthorized_access_attempts: 9,
  generated_at: "x",
};
const charts = {
  users_by_role: [{ role: "admin", count: 3 }],
  access_distribution: [{ access_source: "explicit_grant", count: 12 }],
  conflicts_by_resource_type: [],
  broad_access_users: [
    {
      user_id: "u1",
      name: "Ada",
      email: "ada@example.com",
      role: "admin",
      reason: "Allow rule for all documents",
    },
  ],
  failed_access_attempts: [{ date: "2026-06-18", count: 4 }],
  generated_at: "x",
};
const row = (over: Record<string, unknown> = {}) => ({
  id: "r1",
  user_id: "u1",
  user_name: "Ada",
  user_email: "ada@example.com",
  role: "admin",
  team: "Finance",
  resource_id: "doc-1",
  resource_type: "document",
  resource_label: "Budget.pdf",
  access_level: "export",
  access_source: "explicit_grant",
  conflict_status: null,
  last_access: null,
  grant_id: "g1",
  conflict_id: null,
  ...over,
});
const listOf = (items: unknown[], total = items.length) => ({
  items,
  total,
  page: 1,
  page_size: 25,
});
const press = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const choose = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  for (const value of Object.values(m)) {
    if (typeof value === "function") value.mockReset().mockResolvedValue({});
  }
  m.permissions = new Set([
    "security_center:view",
    "security_center:configure",
  ]);
  m.summary.mockResolvedValue(summary);
  m.charts.mockResolvedValue(charts);
  m.rows.mockResolvedValue(listOf([row()]));
  setAddress("/admin/people/access?tab=report");
});

it("loads nothing without security_center:view", () => {
  m.permissions = new Set();
  renderWithProviders(<AdminPermissionsAccessPage />);
  expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
  expect(m.summary).not.toHaveBeenCalled();
  expect(m.rows).not.toHaveBeenCalled();
});

describe("numbers", () => {
  it("names what stands out and keeps the rest on demand", async () => {
    renderWithProviders(<AdminPermissionsAccessPage />);
    const look = within(
      await screen.findByRole("region", { name: "Worth a look" }),
    );
    expect(look.getByText("Broad access users: 2")).toBeInTheDocument();
    expect(
      look.getByText("Unauthorized access attempts: 9"),
    ).toBeInTheDocument();
    expect(look.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("External users (estimated)")).toBeInTheDocument();
    expect(screen.getByText("41")).toBeInTheDocument();
    expect(
      await screen.findByText("Allow rule for all documents"),
    ).toBeInTheDocument();
    expect(screen.getByText("2026-06-18")).toBeInTheDocument();
    expect(screen.getByText("No data yet.")).toBeInTheDocument();
  });

  it("says when nothing stands out", async () => {
    m.summary.mockResolvedValue({
      ...summary,
      external_users_is_heuristic: false,
      broad_access_users: 0,
      unauthorized_access_attempts: 0,
    });
    m.charts.mockResolvedValue({
      ...charts,
      conflicts_by_resource_type: [{ resource_type: "document", count: 1 }],
    });
    renderWithProviders(<AdminPermissionsAccessPage />);
    expect(await screen.findByText("Nothing stands out.")).toBeInTheDocument();
    expect(screen.getByText("External users")).toBeInTheDocument();
  });

  it("shows failed numbers instead of hiding them", async () => {
    m.summary.mockRejectedValueOnce(apiError(500, "Summary is down"));
    m.charts.mockRejectedValueOnce(apiError(500, "Charts are down"));
    renderWithProviders(<AdminPermissionsAccessPage />);
    await waitFor(() =>
      expect(
        screen.getAllByRole("button", { name: "Retry", hidden: true }),
      ).toHaveLength(2),
    );
    for (const retry of screen.getAllByRole("button", {
      name: "Retry",
      hidden: true,
    })) {
      fireEvent.click(retry);
    }
    expect(await screen.findByText("Worth a look")).toBeInTheDocument();
    expect(await screen.findByText("Users by role")).toBeInTheDocument();
  });
});

describe("rows", () => {
  it("shows person, access, item and source, with fallbacks", async () => {
    m.rows.mockResolvedValue(
      listOf([
        row({ conflict_status: "open" }),
        row({
          id: "r2",
          user_id: null,
          user_name: null,
          user_email: null,
          role: null,
          resource_label: null,
          resource_id: null,
          grant_id: null,
        }),
        row({ id: "r3", user_name: null, resource_label: null }),
      ]),
    );
    renderWithProviders(<AdminPermissionsAccessPage />);
    const first = within(
      (await screen.findByText("Budget.pdf")).closest("tr")!,
    );
    expect(first.getByText("ada@example.com · admin")).toBeInTheDocument();
    expect(first.getByText("Export")).toBeInTheDocument();
    expect(first.getByText("Allow rule")).toBeInTheDocument();
    expect(first.getByText("Conflict: open")).toBeInTheDocument();
    expect(screen.getAllByText("Unknown user")).toHaveLength(2);
    expect(screen.getByText("doc-1")).toBeInTheDocument();
    // A row without person, item and rule has nothing to do.
    expect(
      screen.getAllByRole("button", { name: /^Actions for/ }),
    ).toHaveLength(2);
    expect(
      screen.getByRole("button", { name: "Actions for ada@example.com" }),
    ).toBeInTheDocument();
  });

  it("shows the team when asked for", async () => {
    renderWithProviders(<AdminPermissionsAccessPage />);
    await screen.findByText("Budget.pdf");
    expect(screen.queryByText("Finance")).toBeNull();
    press("Columns");
    fireEvent.click(screen.getByRole("checkbox", { name: "Team" }));
    expect(screen.getByText("Finance")).toBeInTheDocument();
    m.rows.mockResolvedValue(listOf([row({ team: null })]));
    press("Refresh");
    await waitFor(() => expect(screen.queryByText("Finance")).toBeNull());
  });

  it("filters, searches and turns pages", async () => {
    m.rows.mockResolvedValue(listOf([row()], 60));
    renderWithProviders(<AdminPermissionsAccessPage />);
    await screen.findByText("Budget.pdf");
    press(/next/i);
    await waitFor(() =>
      expect(m.rows).toHaveBeenLastCalledWith({ page: 2, page_size: 25 }),
    );
    choose(/^Role/, "security_admin");
    choose(/^Access source/, "connector_acl");
    press("Filters");
    choose(/^Resource type/, "collection");
    choose(/^Conflict status/, "open");
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: " ada " },
    });
    await waitFor(() =>
      expect(m.rows).toHaveBeenLastCalledWith({
        role: "security_admin",
        access_source: "connector_acl",
        resource_type: "collection",
        conflict_status: "open",
        search: "ada",
        page: 1,
        page_size: 25,
      }),
    );
    choose(/^Role/, "");
    await waitFor(() =>
      expect(m.rows).toHaveBeenLastCalledWith(
        expect.objectContaining({ role: undefined }),
      ),
    );
  });

  it("shows an error with retry", async () => {
    m.rows.mockRejectedValueOnce(apiError(500, "Rows are down"));
    m.rows.mockResolvedValue(listOf([]));
    renderWithProviders(<AdminPermissionsAccessPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/No access rows/)).toBeInTheDocument();
  });

  it("opens the checker filled with the row", async () => {
    renderWithProviders(<AdminPermissionsAccessPage />);
    await chooseRowAction("Check this access");
    expect(currentAddress()).toBe(
      "/admin/people/access?tab=check&user=u1&resource_type=document&action=export&resource=doc-1",
    );
  });

  it("uses 'view' for levels the checker does not know", async () => {
    m.rows.mockResolvedValue(
      listOf([row({ access_level: "read_only", resource_id: null })]),
    );
    renderWithProviders(<AdminPermissionsAccessPage />);
    await chooseRowAction("Check this access");
    expect(currentAddress()).toBe(
      "/admin/people/access?tab=check&user=u1&resource_type=document&action=view",
    );
  });

  it("opens the rules", async () => {
    renderWithProviders(<AdminPermissionsAccessPage />);
    await chooseRowAction("Open access rules");
    expect(currentAddress()).toBe("/admin/people/roles?tab=access");
  });

  it("removes access after a question", async () => {
    m.revoke.mockRejectedValueOnce(apiError(500, "Not removed"));
    m.rows.mockResolvedValue(listOf([row({ resource_label: null })]));
    renderWithProviders(<AdminPermissionsAccessPage />);
    await chooseRowAction("Remove access");
    const dialog = within(screen.getByRole("dialog"));
    expect(
      dialog.getByText("Ada loses the extra access to Document at once."),
    ).toBeInTheDocument();
    expect(m.revoke).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: "Remove access" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Not removed");
    fireEvent.click(dialog.getByRole("button", { name: "Remove access" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(m.revoke).toHaveBeenLastCalledWith("g1");
    await chooseRowAction("Remove access");
    press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("starts work on a conflict and shows a failure", async () => {
    m.setStatus.mockRejectedValue(apiError(500, "Not changed"));
    m.rows.mockResolvedValue(
      listOf([row({ conflict_id: "x1", grant_id: null })]),
    );
    renderWithProviders(<AdminPermissionsAccessPage />);
    await openRowMenu();
    expect(screen.queryByRole("button", { name: "Remove access" })).toBeNull();
    press("Look into the conflict");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not changed");
    expect(m.setStatus).toHaveBeenCalledWith("x1", {
      status: "investigating",
    });
  });
});

describe("export", () => {
  it("is for security_center:configure only", async () => {
    m.permissions = new Set(["security_center:view"]);
    renderWithProviders(<AdminPermissionsAccessPage />);
    await screen.findByText("Budget.pdf");
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  });

  it("downloads the filtered report, and shows a failure", async () => {
    const createObjectURL = vi.fn(() => "blob:x");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL, revokeObjectURL }),
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    m.exportReport.mockResolvedValueOnce(new Blob(["a"]));
    m.exportReport.mockRejectedValueOnce(apiError(500, "No export"));
    renderWithProviders(<AdminPermissionsAccessPage />);
    await screen.findByText("Budget.pdf");
    choose(/^Role/, "admin");
    press("Export CSV");
    await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith("blob:x"));
    expect(m.exportReport).toHaveBeenCalledWith({ role: "admin" });
    expect(click).toHaveBeenCalledOnce();
    press("Export CSV");
    expect(await screen.findByRole("alert")).toHaveTextContent("No export");
    click.mockRestore();
    vi.unstubAllGlobals();
  });
});
