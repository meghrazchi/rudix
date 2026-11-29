import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminServiceAccountsPage } from "@/components/admin/AdminServiceAccountsPage";

const m = vi.hoisted(() => ({
  perms: new Set<string>(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  deactivate: vi.fn(),
  reactivate: vi.fn(),
  listTokens: vi.fn(),
  createToken: vi.fn(),
  revoke: vi.fn(),
  rotate: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: (p: string) => m.perms.has(p) }),
}));

vi.mock("@/lib/api/service-accounts", () => ({
  VALID_SCOPES: ["documents:read", "chat:write"],
  VALID_ENVIRONMENTS: ["production", "ci"],
  listServiceAccounts: () => m.list(),
  createServiceAccount: (b: unknown) => m.create(b),
  updateServiceAccount: (id: string, b: unknown) => m.update(id, b),
  deactivateServiceAccount: (id: string) => m.deactivate(id),
  reactivateServiceAccount: (id: string) => m.reactivate(id),
  listTokens: (id: string) => m.listTokens(id),
  createToken: (id: string, b: unknown) => m.createToken(id, b),
  revokeToken: (a: string, t: string) => m.revoke(a, t),
  rotateToken: (a: string, t: string) => m.rotate(a, t),
}));

const account = (over: Record<string, unknown> = {}) => ({
  id: "a1",
  organization_id: "org-1",
  name: "CI pipeline",
  description: "builds",
  environment: "ci",
  scopes: ["documents:read"],
  is_active: true,
  last_used_at: null,
  created_by_id: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

const token = (over: Record<string, unknown> = {}) => ({
  id: "t1",
  service_account_id: "a1",
  name: "Primary",
  token_prefix: "svc_abcd",
  status: "active",
  expires_at: null,
  last_used_at: null,
  created_by_id: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminServiceAccountsPage />
    </QueryClientProvider>,
  );
}

function grantAll() {
  m.perms = new Set([
    "service_accounts:list",
    "service_accounts:create",
    "service_accounts:manage",
    "service_accounts:revoke",
  ]);
}

describe("AdminServiceAccountsPage", () => {
  beforeEach(() => {
    grantAll();
    for (const f of Object.values(m))
      if (typeof f === "function") f.mockReset();
    m.list.mockResolvedValue({ items: [account()], total: 1 });
    m.listTokens.mockResolvedValue({ items: [token()], total: 1 });
  });

  it("is forbidden without list permission and does not fetch", () => {
    m.perms = new Set();
    renderPage();
    expect(
      screen.getByText(/service_accounts:list permission/),
    ).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows forbidden for a 403 and an error for other failures", async () => {
    m.list.mockRejectedValueOnce({ status: 403 });
    const { unmount } = renderPage();
    expect(
      await screen.findByText(/do not have access to service account/),
    ).toBeInTheDocument();
    unmount();
    m.list.mockRejectedValueOnce(new Error("boom"));
    renderPage();
    await waitFor(() =>
      expect(screen.queryByText("Service Accounts")).toBeNull(),
    );
    expect(
      screen.queryByText(/do not have access to service account/),
    ).toBeNull();
  });

  it("lists active and inactive accounts; read-only users get no actions", async () => {
    m.perms = new Set(["service_accounts:list"]);
    m.list.mockResolvedValue({
      items: [account(), account({ id: "a2", name: "Old", is_active: false })],
      total: 2,
    });
    renderPage();
    expect(await screen.findByText("CI pipeline")).toBeVisible();
    expect(screen.getByText("Old")).toBeVisible();
    expect(screen.getAllByText("Never used")).toHaveLength(2);
    expect(screen.queryByText("+ Create service account")).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Deactivate" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reactivate" })).toBeNull();
    expect(screen.getAllByRole("button", { name: "Tokens" })).toHaveLength(2);
  });

  it("shows the empty state with a create shortcut", async () => {
    m.list.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    expect(await screen.findByText(/No active service accounts/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Create one" }));
    expect(await screen.findByText("Create Service Account")).toBeVisible();
  });

  it("creates an account with trimmed fields and chosen scopes", async () => {
    m.create.mockResolvedValue(account());
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Create service account" }),
    );
    const submit = screen.getByRole("button", { name: "Create account" });
    expect(submit).toBeDisabled();
    await userEvent.type(
      screen.getByPlaceholderText("e.g. CI pipeline, Connector sync"),
      "  Sync bot ",
    );
    await userEvent.type(
      screen.getByPlaceholderText("Optional description"),
      "desc",
    );
    await userEvent.selectOptions(screen.getByRole("combobox"), "ci");
    await userEvent.click(screen.getByLabelText("Chat — write"));
    await userEvent.click(screen.getByLabelText("Documents — read"));
    await userEvent.click(screen.getByLabelText("Documents — read"));
    await userEvent.click(submit);
    await waitFor(() => expect(m.create).toHaveBeenCalled());
    expect(m.create.mock.calls[0][0]).toEqual({
      name: "Sync bot",
      description: "desc",
      environment: "ci",
      scopes: ["chat:write"],
    });
    await waitFor(() =>
      expect(screen.queryByText("Create Service Account")).toBeNull(),
    );
  });

  it("shows create errors and allows cancel", async () => {
    m.create.mockRejectedValue(new Error("name taken"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Create service account" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("e.g. CI pipeline, Connector sync"),
      "x",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Create account" }),
    );
    await waitFor(() => expect(m.create).toHaveBeenCalled());
    expect(m.create.mock.calls[0][0].description).toBeNull();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Create account" }),
      ).toBeEnabled(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Create Service Account")).toBeNull();
  });

  it("edits an account without scope selection", async () => {
    m.update.mockResolvedValue(account({ name: "Renamed" }));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit Service Account")).toBeVisible();
    expect(screen.queryByLabelText("Chat — write")).toBeNull();
    const name = screen.getByDisplayValue("CI pipeline");
    await userEvent.clear(name);
    await userEvent.type(name, "Renamed");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(m.update).toHaveBeenCalledWith("a1", {
        name: "Renamed",
        description: "builds",
        environment: "ci",
      }),
    );
  });

  it("confirms deactivation, surfaces errors, and can cancel", async () => {
    m.deactivate.mockRejectedValueOnce(new Error("cannot"));
    m.deactivate.mockResolvedValueOnce({});
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Deactivate" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(/Deactivate .CI pipeline.\?/),
    ).toBeVisible();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Deactivate" }),
    );
    await waitFor(() => expect(m.deactivate).toHaveBeenCalledWith("a1"));
    await userEvent.click(
      await within(dialog).findByRole("button", { name: "Deactivate" }),
    );
    await waitFor(() => expect(m.deactivate).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("cancels the deactivate dialog without calling the API", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Deactivate" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(m.deactivate).not.toHaveBeenCalled();
  });

  it("reactivates an inactive account", async () => {
    m.list.mockResolvedValue({
      items: [account({ is_active: false })],
      total: 1,
    });
    m.reactivate.mockResolvedValue({});
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Reactivate" }),
    );
    await waitFor(() => expect(m.reactivate).toHaveBeenCalledWith("a1"));
    expect(screen.getByText(/No active service accounts/)).toBeVisible();
  });

  it("shows tokens, rotates one and displays the raw token once", async () => {
    m.listTokens.mockResolvedValue({
      items: [token(), token({ id: "t2", name: "Old", status: "revoked" })],
      total: 2,
    });
    m.rotate.mockResolvedValue({
      ...token({ id: "t3" }),
      raw_token: "svc_RAW",
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    expect(await screen.findByText("(1 active)")).toBeVisible();
    expect(screen.getByText("Revoked (1)")).toBeVisible();
    expect(screen.getAllByRole("button", { name: "Rotate" })).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: "Rotate" }));
    await waitFor(() => expect(m.rotate).toHaveBeenCalledWith("a1", "t1"));
    expect(
      await screen.findByText("Token created — copy it now"),
    ).toBeVisible();
    expect(screen.getByText("svc_RAW")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Copy token" }));
    expect(await screen.findByText("Copied!")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText("svc_RAW")).toBeNull();
  });

  it("revokes a token after confirmation and reports failures", async () => {
    m.revoke.mockRejectedValueOnce(new Error("revoke failed"));
    m.revoke.mockResolvedValueOnce({});
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Revoke" }),
    );
    const dialog = await screen.findByRole("dialog", { name: /Revoke/ });
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Revoke token" }),
    );
    await waitFor(() => expect(m.revoke).toHaveBeenCalledWith("a1", "t1"));
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Revoke token" }),
      ).toBeEnabled(),
    );
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Revoke token" }),
    );
    await waitFor(() => expect(m.revoke).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /Revoke/ })).toBeNull(),
    );
  });

  it("cancels the revoke dialog", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Revoke" }),
    );
    const dialog = await screen.findByRole("dialog", { name: /Revoke/ });
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(m.revoke).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: /Revoke/ })).toBeNull();
  });

  it("issues a token from an empty token list", async () => {
    m.listTokens.mockResolvedValue({ items: [], total: 0 });
    m.createToken.mockResolvedValue({ ...token(), raw_token: "svc_NEW" });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    expect(await screen.findByText(/No tokens yet/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Issue one" }));
    expect(await screen.findByText("Issue Token")).toBeVisible();
    expect(screen.getByRole("button", { name: "Issue token" })).toBeDisabled();
    await userEvent.type(
      screen.getByPlaceholderText("e.g. Primary, GitHub Actions"),
      " ci ",
    );
    await userEvent.click(screen.getByRole("button", { name: "Issue token" }));
    await waitFor(() =>
      expect(m.createToken).toHaveBeenCalledWith("a1", { name: "ci" }),
    );
    expect(await screen.findByText("svc_NEW")).toBeVisible();
  });

  it("reports token issuing errors and closes back to tokens", async () => {
    m.createToken.mockRejectedValue(new Error("limit reached"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Issue token" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("e.g. Primary, GitHub Actions"),
      "x",
    );
    await userEvent.click(screen.getByRole("button", { name: "Issue token" }));
    await waitFor(() => expect(m.createToken).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Issue token" })).toBeEnabled(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("(1 active)")).toBeVisible();
  });

  it("hides issue/rotate/revoke for inactive accounts", async () => {
    m.list.mockResolvedValue({
      items: [account({ is_active: false })],
      total: 1,
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Tokens" }),
    );
    expect(await screen.findByText(/Primary/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "+ Issue token" })).toBeNull();
    expect(screen.getByText(/CI • Inactive/)).toBeVisible();
  });
});
