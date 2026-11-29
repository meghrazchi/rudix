import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminPermissionsAccessPage } from "@/components/admin/AdminPermissionsAccessPage";

const m = vi.hoisted(() => ({
  perms: new Set<string>(),
  summary: vi.fn(),
  charts: vi.fn(),
  rows: vi.fn(),
  exportCsv: vi.fn(),
  revoke: vi.fn(),
  conflict: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: (p: string) => m.perms.has(p) }),
}));
vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({
    data,
  }: {
    data: Array<{ label: string; value: number }>;
  }) => (
    <ul data-testid="chart">
      {data.map((d) => (
        <li key={d.label}>{`${d.label}=${d.value}`}</li>
      ))}
    </ul>
  ),
}));
vi.mock("@/lib/api/permissions-access", () => ({
  getPermissionsAccessSummary: () => m.summary(),
  getPermissionsAccessCharts: () => m.charts(),
  listPermissionsAccessRows: (q: unknown) => m.rows(q),
  exportPermissionsAccessReport: (q: unknown) => m.exportCsv(q),
}));
vi.mock("@/lib/api/permissions", () => ({
  revokeResourceGrant: (id: string) => m.revoke(id),
}));
vi.mock("@/lib/api/conflicts", () => ({
  updateConflictStatus: (id: string, p: unknown) => m.conflict(id, p),
}));

const summary = {
  total_users: 42,
  admin_users: 3,
  external_users: 5,
  external_users_is_heuristic: true,
  broad_access_users: 0,
  permission_conflicts_open: 4,
  orphaned_grants: 1,
  expired_active_grants: 6,
  connector_acl_mismatches: 2,
  resources_without_owner: 7,
  unauthorized_access_attempts: 9,
  generated_at: "x",
};

const charts = {
  users_by_role: [{ role: "member", count: 30 }],
  access_distribution: [{ access_source: "explicit_grant", count: 12 }],
  conflicts_by_resource_type: [],
  broad_access_users: [
    {
      user_id: "u1",
      name: "Ada",
      email: "a@x.com",
      role: "member",
      reason: "r",
    },
  ],
  failed_access_attempts: [{ date: "2026-08-29", count: 3 }],
  generated_at: "x",
};

function row(over: Record<string, unknown> = {}) {
  return {
    id: "r1",
    user_id: "u1",
    user_name: "Grace",
    user_email: "g@x.com",
    role: "member",
    team: null,
    resource_id: "res-1",
    resource_type: "document",
    resource_label: "policy.pdf",
    access_level: "view",
    access_source: "explicit_grant",
    conflict_status: null,
    last_access: null,
    grant_id: null,
    conflict_id: null,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminPermissionsAccessPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.perms = new Set(["security_center:view", "security_center:configure"]);
  m.summary.mockResolvedValue(summary);
  m.charts.mockResolvedValue(charts);
  m.rows.mockResolvedValue({
    items: [row()],
    total: 1,
    page: 1,
    page_size: 25,
  });
});

describe("AdminPermissionsAccessPage cov2", () => {
  it("renders heuristic metric label, zero-warn tone and chart data", async () => {
    renderPage();
    await screen.findByText("Ada");
    expect(
      screen.getByText("Broad access users", { selector: "p" }),
    ).toBeInTheDocument();
    expect(screen.getByText("08-29=3")).toBeInTheDocument();
    expect(screen.getAllByText("No data yet.").length).toBeGreaterThan(0);
    const zero = screen.getByText("0", { selector: "p" });
    expect(zero).not.toHaveClass("text-amber-600");
    expect(screen.getByText("4", { selector: "p" })).toHaveClass(
      "text-amber-600",
    );
  });

  it("shows empty broad-access users card", async () => {
    m.charts.mockResolvedValue({ ...charts, broad_access_users: [] });
    renderPage();
    await screen.findByText("08-29=3");
    expect(screen.getAllByText(/no data|none/i).length).toBeGreaterThan(0);
  });

  it("omits summary and charts when those queries fail", async () => {
    m.summary.mockRejectedValue(new Error("s"));
    m.charts.mockRejectedValue(new Error("c"));
    renderPage();
    await screen.findByText("policy.pdf");
    expect(screen.queryByText("Total users")).toBeNull();
    expect(screen.queryByTestId("chart")).toBeNull();
  });

  it("hides export without configure permission", async () => {
    m.perms = new Set(["security_center:view"]);
    renderPage();
    await screen.findByText("policy.pdf");
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
  });

  it("shows the forbidden state without view permission", () => {
    m.perms = new Set();
    renderPage();
    expect(screen.getByText(/admin access restricted/i)).toBeInTheDocument();
    expect(m.rows).not.toHaveBeenCalled();
  });

  it("exports with the active filters and reports failures", async () => {
    const user = userEvent.setup();
    const create = vi.fn(() => "blob:p");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    m.exportCsv.mockResolvedValueOnce(new Blob(["x"]));
    renderPage();
    await screen.findByText("policy.pdf");
    await user.type(screen.getByLabelText("Search"), " ada ");
    await user.click(screen.getByRole("button", { name: "Export" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("blob:p"));
    expect(m.exportCsv).toHaveBeenCalledWith({ search: "ada" });
    m.exportCsv.mockRejectedValueOnce(new Error("export failed hard"));
    await user.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByText("export failed hard")).toBeInTheDocument();
    click.mockRestore();
  });

  it("applies all filters to the rows query and paginates", async () => {
    const user = userEvent.setup();
    m.rows.mockResolvedValue({
      items: [row()],
      total: 60,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("policy.pdf");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(m.rows).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
      ),
    );
    await user.click(screen.getByRole("button", { name: "Prev" }));
    await user.selectOptions(screen.getByLabelText("Role"), "admin");
    await user.selectOptions(
      screen.getByLabelText("Access source"),
      "connector_acl",
    );
    await user.type(screen.getByLabelText("Resource type"), "document");
    await user.selectOptions(screen.getByLabelText("Conflict status"), "open");
    await user.type(screen.getByLabelText("Search"), "x");
    await waitFor(() =>
      expect(m.rows).toHaveBeenLastCalledWith({
        role: "admin",
        access_source: "connector_acl",
        resource_type: "document",
        conflict_status: "open",
        search: "x",
        page: 1,
        page_size: 25,
      }),
    );
  });

  it("shows rows states: empty, error with retry", async () => {
    const user = userEvent.setup();
    m.rows.mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText(/no .*match|no rows|no access/i);
    m.rows.mockRejectedValue(new Error("rows down"));
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("rows down");
    m.rows.mockResolvedValue({
      items: [row()],
      total: 1,
      page: 1,
      page_size: 25,
    });
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("policy.pdf");
  });

  it("renders row variants with debugger links and fallbacks", async () => {
    m.rows.mockResolvedValue({
      items: [
        row({
          id: "a",
          user_id: null,
          user_name: null,
          resource_id: null,
          resource_label: null,
          access_level: "read_only",
          conflict_status: "open",
          last_access: "not-a-date",
        }),
        row({
          id: "b",
          resource_label: null,
          access_level: "manage",
          last_access: "2026-08-01T00:00:00Z",
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("Grace");
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getByText("open", { selector: "span" })).toBeInTheDocument();
    const debuggers = screen.getAllByRole("link", { name: /debugger/i });
    expect(debuggers).toHaveLength(1);
    expect(debuggers[0]).toHaveAttribute(
      "href",
      "/admin/access-debugger?user=u1&resource_type=document&action=manage&resource=res-1",
    );
    expect(screen.getAllByRole("link", { name: /review user/i })).toHaveLength(
      1,
    );
    expect(
      screen.getAllByRole("link", { name: /review resource/i }),
    ).toHaveLength(1);
  });

  it("renders optional user columns when present and absent", async () => {
    m.rows.mockResolvedValue({
      items: [
        row({ id: "a", user_email: null, role: null, team: "Platform" }),
        row({ id: "b", user_name: "Hopper", team: null }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("Platform");
    expect(screen.getByText("g@x.com")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(3);
  });

  it("falls back to the view action for non-debugger access levels", async () => {
    m.rows.mockResolvedValue({
      items: [row({ access_level: "read_only", resource_id: null })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    renderPage();
    const link = await screen.findByRole("link", { name: /debugger/i });
    expect(link).toHaveAttribute(
      "href",
      "/admin/access-debugger?user=u1&resource_type=document&action=view",
    );
  });

  it("removes broad access grants and shows pending/error states", async () => {
    const user = userEvent.setup();
    m.rows.mockResolvedValue({
      items: [row({ grant_id: "g1" })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    m.revoke.mockRejectedValueOnce(new Error("revoke denied"));
    renderPage();
    await screen.findByText("Grace");
    await user.click(screen.getByRole("button", { name: /remove/i }));
    expect(await screen.findByText("revoke denied")).toBeInTheDocument();
    m.revoke.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: /remove/i }));
    expect(
      await screen.findByRole("button", { name: /removing/i }),
    ).toBeDisabled();
    expect(m.revoke).toHaveBeenCalledWith("g1");
  });

  it("moves conflicts to investigating and handles errors", async () => {
    const user = userEvent.setup();
    m.rows.mockResolvedValue({
      items: [row({ conflict_id: "c1", conflict_status: "open" })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    m.conflict.mockRejectedValueOnce(new Error("conflict failed"));
    renderPage();
    await screen.findByText("Grace");
    await user.click(screen.getByRole("button", { name: /fix conflict/i }));
    expect(await screen.findByText("conflict failed")).toBeInTheDocument();
    m.conflict.mockResolvedValueOnce({});
    await user.click(screen.getByRole("button", { name: /fix conflict/i }));
    await waitFor(() =>
      expect(m.conflict).toHaveBeenLastCalledWith("c1", {
        status: "investigating",
      }),
    );
    m.conflict.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: /fix conflict/i }));
    expect(
      await screen.findByRole("button", { name: /fixing/i }),
    ).toBeDisabled();
  });

  it("refresh refetches all queries", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("policy.pdf");
    const before = m.summary.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(m.summary.mock.calls.length).toBeGreaterThan(before),
    );
    expect(within(document.body).getByText("policy.pdf")).toBeInTheDocument();
  });
});
