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

import { AdminAccessDebuggerPage } from "@/components/admin/AdminAccessDebuggerPage";

const m = vi.hoisted(() => ({
  allowed: true,
  search: vi.fn(),
  simulate: vi.fn(),
  params: new URLSearchParams(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => m.allowed }),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: (q: unknown) => m.search(q),
  simulateAccess: (p: unknown) => m.simulate(p),
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => m.params,
  usePathname: () => "/admin/access-debugger",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const alice = {
  user_id: "u-1",
  display_name: "Alice",
  email: "alice@example.com",
  role: "member",
};
const noName = {
  user_id: "u-2",
  display_name: null,
  email: "zed@example.com",
  role: "admin",
};

function result(over: Record<string, unknown> = {}) {
  return {
    decision: "allow",
    extended_status: "allowed",
    matched_rule: "rule_x",
    deny_reason: null,
    subject_user_id: "u-1",
    subject_display_name: null,
    subject_email: "alice@example.com",
    subject_role: "member",
    resource_type: "document",
    resource_id: null,
    action: "view",
    trace: [],
    reason_chain: [],
    effective_permissions: [],
    remediation: [],
    troubleshooting_links: [],
    request_id: "req-1",
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminAccessDebuggerPage />
    </QueryClientProvider>,
  );
}

async function pickUser(
  user: ReturnType<typeof userEvent.setup>,
  name: string,
) {
  await user.click(screen.getByRole("combobox", { name: "Search user" }));
  await user.click(await screen.findByText(name));
}

beforeEach(() => {
  vi.clearAllMocks();
  m.allowed = true;
  m.params = new URLSearchParams();
  m.search.mockResolvedValue({ items: [alice, noName], total: 2 });
  m.simulate.mockResolvedValue(result());
});

describe("AdminAccessDebuggerPage cov2", () => {
  it("prefills the form from query params and resolves the user", async () => {
    m.params = new URLSearchParams(
      "user=u-2&resource_type=collection&action=manage&resource=res-9",
    );
    renderPage();
    await waitFor(() =>
      expect(m.search).toHaveBeenCalledWith({ q: "u-2", limit: 1 }),
    );
    expect(
      await screen.findByDisplayValue("zed@example.com"),
    ).toBeInTheDocument();
    expect(screen.getByDisplayValue("collection")).toBeInTheDocument();
    expect(screen.getByDisplayValue("manage")).toBeInTheDocument();
    expect(screen.getByDisplayValue("res-9")).toBeInTheDocument();
  });

  it("falls back to the first search hit and ignores empty results", async () => {
    m.params = new URLSearchParams("user=missing");
    renderPage();
    expect(await screen.findByDisplayValue("Alice")).toBeInTheDocument();
  });

  it("selects nothing when the deep-linked user has no match", async () => {
    m.params = new URLSearchParams("user=ghost");
    m.search.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    await waitFor(() => expect(m.search).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Simulate" })).toBeDisabled(),
    );
  });

  it("does not apply a deep-linked user after unmount", async () => {
    m.params = new URLSearchParams("user=u-1");
    let release: (v: unknown) => void = () => {};
    m.search.mockReturnValue(new Promise((r) => (release = r)));
    const view = renderPage();
    view.unmount();
    release({ items: [alice], total: 1 });
    await Promise.resolve();
    expect(m.search).toHaveBeenCalledTimes(1);
  });

  it("shows searching, clears the selection and deselects on typing", async () => {
    const user = userEvent.setup();
    let release: (v: unknown) => void = () => {};
    m.search.mockReturnValue(new Promise((r) => (release = r)));
    renderPage();
    await user.click(screen.getByRole("combobox", { name: "Search user" }));
    expect(await screen.findByText("Searching…")).toBeInTheDocument();
    release({ items: [noName], total: 1 });
    await user.click(
      await screen.findByRole("option", { name: /zed@example\.com\s*admin/ }),
    );
    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "Search user" })).toHaveValue(
        "zed@example.com",
      ),
    );
    await user.click(
      screen.getByRole("button", { name: "Clear user selection" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "Search user" })).toHaveValue(
        "",
      ),
    );

    m.search.mockResolvedValue({ items: [alice], total: 1 });
    await user.type(
      screen.getByRole("combobox", { name: "Search user" }),
      "Al",
    );
    // Wait for the search of the whole term, then select in the same tick: an
    // option from the shorter query can be replaced before a click reaches it.
    await waitFor(() =>
      expect(m.search).toHaveBeenLastCalledWith({ q: "Al", limit: 10 }),
    );
    await waitFor(() => {
      fireEvent.mouseDown(screen.getByRole("option", { name: /Alice/ }));
    });
    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "Search user" })).toHaveValue(
        "Alice",
      ),
    );
    await user.type(screen.getByRole("combobox", { name: "Search user" }), "x");
    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "Search user" })).toHaveValue(
        "Alicex",
      ),
    );
    expect(screen.getByRole("button", { name: "Simulate" })).toBeDisabled();
  });

  it("closes the dropdown on blur", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderPage();
    const input = screen.getByRole("combobox", { name: "Search user" });
    fireEvent.focus(input);
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.blur(input);
    await vi.advanceTimersByTimeAsync(200);
    expect(input).toHaveAttribute("aria-expanded", "false");
    vi.useRealTimers();
  });

  it("submits with a trimmed resource id and shows pending then the result", async () => {
    const user = userEvent.setup();
    let release: (v: unknown) => void = () => {};
    m.simulate.mockReturnValue(new Promise((r) => (release = r)));
    renderPage();
    await pickUser(user, "Alice");
    const selects = screen.getAllByRole("combobox");
    await user.selectOptions(selects[1], "citation");
    await user.selectOptions(selects[2], "cite");
    await user.type(
      screen.getByPlaceholderText("UUID of the specific resource"),
      "  r-1  ",
    );
    await user.click(screen.getByRole("button", { name: "Simulate" }));
    expect(await screen.findByTestId("loading-state")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Simulating…" })).toBeDisabled();
    release(result({ resource_id: "r-1" }));
    await screen.findByTestId("result-panel");
    expect(m.simulate).toHaveBeenCalledWith({
      subject_user_id: "u-1",
      resource_type: "citation",
      action: "cite",
      resource_id: "r-1",
    });
    expect(screen.getByText("r-1", { selector: "p" })).toBeInTheDocument();
    expect(screen.getAllByText("alice@example.com").length).toBeGreaterThan(0);
    expect(screen.getByText("Request ID: req-1")).toBeInTheDocument();
  });

  it("shows an error when simulation fails and clears prior result", async () => {
    const user = userEvent.setup();
    m.simulate.mockRejectedValueOnce(new Error("sim down"));
    renderPage();
    await pickUser(user, "Alice");
    await user.click(screen.getByRole("button", { name: "Simulate" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("sim down");
    expect(screen.getByTestId("empty-state")).toBeInTheDocument();
  });

  it.each([
    ["inherited", "Allowed (via collection)", "↑"],
    ["denied", "Denied", "✗"],
    ["restricted", "Restricted (connector ACL)", "⊘"],
    ["unavailable", "Unavailable", "—"],
    ["stale_acl", "Stale ACL", "⚠"],
    ["unknown", "Unknown", "?"],
    ["something_new", "Unknown", "?"],
  ])("renders the %s status", async (status, label, icon) => {
    const user = userEvent.setup();
    m.simulate.mockResolvedValue(
      result({ extended_status: status, deny_reason: "no_grant" }),
    );
    renderPage();
    await pickUser(user, "Alice");
    await user.click(screen.getByRole("button", { name: "Simulate" }));
    const panel = await screen.findByTestId("result-panel");
    expect(within(panel).getByText(label)).toBeInTheDocument();
    expect(within(panel).getByText(icon)).toBeInTheDocument();
    expect(within(panel).getByText("no_grant")).toBeInTheDocument();
  });

  it("renders reason chain, trace, remediation, links and permissions", async () => {
    const user = userEvent.setup();
    const perms = Array.from({ length: 10 }, (_, i) => `perm:${i}`);
    m.simulate.mockResolvedValue(
      result({
        subject_display_name: "Alice D",
        reason_chain: [
          { layer: "organization_membership", outcome: "pass", detail: "ok" },
          { layer: "role", outcome: "allow", detail: null },
          { layer: "graph_acl", outcome: "deny", detail: "no" },
          { layer: "mystery_layer", outcome: "pass", detail: null },
        ],
        trace: [
          { rule: "r1", outcome: "allow", detail: "d1" },
          { rule: "r2", outcome: "deny", detail: null },
          { rule: "r3", outcome: "skip", detail: null },
        ],
        remediation: ["Grant role A", "Grant role B"],
        troubleshooting_links: [
          { label: "ignored", href: "/admin/audit-logs" },
          { label: "ignored2", href: "/admin/permissions" },
          { label: "Custom doc", href: "/docs/x" },
        ],
        effective_permissions: perms,
      }),
    );
    renderPage();
    await pickUser(user, "Alice");
    await user.click(screen.getByRole("button", { name: "Simulate" }));
    const panel = await screen.findByTestId("result-panel");
    expect(within(panel).getByText("Alice D")).toBeInTheDocument();
    expect(
      within(panel).getByText("Organization Membership"),
    ).toBeInTheDocument();
    expect(within(panel).getByText("Graph ACL")).toBeInTheDocument();
    expect(within(panel).getByText("mystery_layer")).toBeInTheDocument();
    expect(within(panel).getByText("Grant role A")).toBeInTheDocument();
    expect(
      within(panel).getByRole("link", { name: /View audit logs/ }),
    ).toHaveAttribute("href", "/admin/audit-logs");
    expect(
      within(panel).getByRole("link", { name: /View access management/ }),
    ).toBeInTheDocument();
    expect(
      within(panel).getByRole("link", { name: /Custom doc/ }),
    ).toBeInTheDocument();

    await user.click(
      within(panel).getByRole("button", {
        name: /Effective permissions \(10\)/,
      }),
    );
    expect(within(panel).getByText("perm:7")).toBeInTheDocument();
    expect(within(panel).queryByText("perm:8")).toBeNull();
    await user.click(within(panel).getByRole("button", { name: "+2 more" }));
    expect(within(panel).getByText("perm:9")).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Show less" }));
    expect(within(panel).queryByText("perm:9")).toBeNull();

    await user.click(
      within(panel).getByRole("button", { name: /Policy trace \(3 rules\)/ }),
    );
    expect(within(panel).getByText("Skipped")).toBeInTheDocument();
    await user.click(
      within(panel).getByRole("button", { name: /Policy trace/ }),
    );
    expect(within(panel).queryByText("Skipped")).toBeNull();
    await user.click(
      within(panel).getByRole("button", { name: /Effective permissions/ }),
    );
    expect(within(panel).queryByText("perm:0")).toBeNull();
  });

  it("shows few permissions without the expand control", async () => {
    const user = userEvent.setup();
    m.simulate.mockResolvedValue(result({ effective_permissions: ["a:b"] }));
    renderPage();
    await pickUser(user, "Alice");
    await user.click(screen.getByRole("button", { name: "Simulate" }));
    const panel = await screen.findByTestId("result-panel");
    await user.click(
      within(panel).getByRole("button", {
        name: /Effective permissions \(1\)/,
      }),
    );
    expect(within(panel).getByText("a:b")).toBeInTheDocument();
    expect(within(panel).queryByText(/more$/)).toBeNull();
  });

  it("blocks users without security_center:view", () => {
    m.allowed = false;
    renderPage();
    expect(
      screen.getByText(
        "You need the security_center:view permission to use the Access Debugger.",
      ),
    ).toBeInTheDocument();
  });
});
