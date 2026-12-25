import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminServiceAccountsPage } from "@/components/admin/AdminServiceAccountsPage";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  deactivate: vi.fn(),
  reactivate: vi.fn(),
  tokens: vi.fn(),
  createToken: vi.fn(),
  rotateToken: vi.fn(),
  revokeToken: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/service-accounts", async (original) => {
  const { VALID_ENVIRONMENTS, VALID_SCOPES } =
    await original<typeof import("@/lib/api/service-accounts")>();
  return {
    VALID_ENVIRONMENTS,
    VALID_SCOPES,
    listServiceAccounts: () => m.list(),
    createServiceAccount: (request: unknown) => m.create(request),
    updateServiceAccount: (...args: unknown[]) => m.update(...args),
    deactivateServiceAccount: (id: string) => m.deactivate(id),
    reactivateServiceAccount: (id: string) => m.reactivate(id),
    listTokens: (id: string) => m.tokens(id),
    createToken: (...args: unknown[]) => m.createToken(...args),
    rotateToken: (...args: unknown[]) => m.rotateToken(...args),
    revokeToken: (...args: unknown[]) => m.revokeToken(...args),
  };
});

const account = (over: Record<string, unknown> = {}) => ({
  id: "a1",
  name: "Nightly import",
  description: "Loads files",
  environment: "ci",
  scopes: ["documents:write"],
  is_active: true,
  last_used_at: null,
  ...over,
});
const token = (over: Record<string, unknown> = {}) => ({
  id: "t1",
  name: "Main",
  token_prefix: "svc_ab",
  status: "active",
  last_used_at: null,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.permissions = new Set(
    ["list", "create", "manage", "revoke"].map((p) => `service_accounts:${p}`),
  );
  m.list.mockResolvedValue({ items: [account()] });
  m.tokens.mockResolvedValue({
    items: [token({ id: "t0", name: "Old", status: "revoked" }), token()],
  });
});

describe("account list", () => {
  it("needs service_accounts:list", () => {
    m.permissions = new Set();
    renderWithProviders(<AdminServiceAccountsPage />);
    expect(screen.getByText(/service_accounts:list/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("says when the server denies, with the request ID", async () => {
    m.list.mockRejectedValue(apiError(403, "No", "req-3"));
    renderWithProviders(<AdminServiceAccountsPage />);
    expect(await screen.findByText("req-3")).toBeInTheDocument();
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Accounts are down"));
    m.list.mockResolvedValueOnce({});
    renderWithProviders(<AdminServiceAccountsPage />);
    expect(await screen.findByText("Accounts are down")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("No service accounts")).toBeInTheDocument();
  });

  it("lists accounts; people who may only look see the tokens", async () => {
    m.permissions = new Set(["service_accounts:list"]);
    m.list.mockResolvedValue({
      items: [
        account(),
        account({
          id: "a2",
          name: "Off one",
          description: null,
          is_active: false,
          scopes: [],
          last_used_at: "2026-06-01T00:00:00Z",
        }),
      ],
    });
    renderWithProviders(<AdminServiceAccountsPage />);
    const row = within(
      (await screen.findByText("Nightly import")).closest("tr")!,
    );
    for (const text of ["Loads files", "CI", "Change documents", "Active"]) {
      expect(row.getByText(text)).toBeInTheDocument();
    }
    const off = within(screen.getByText("Off one").closest("tr")!);
    expect(off.getByText("Off")).toBeInTheDocument();
    expect(off.getByText("Nothing")).toBeInTheDocument();
    for (const column of ["Name", "Last used", "Status"]) press(column);
    expect(
      screen.queryByRole("button", { name: "Add service account" }),
    ).toBeNull();
    fireEvent.click(row.getByRole("button", { name: "Tokens" }));
    const panel = within(screen.getByRole("dialog"));
    expect(await panel.findByText("Main")).toBeInTheDocument();
    expect(panel.queryByRole("button", { name: "Add token" })).toBeNull();
    expect(panel.queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });
});

describe("changing accounts", () => {
  it("creates an account with trimmed values", async () => {
    m.create.mockRejectedValueOnce(apiError(409, "Name is taken"));
    renderWithProviders(<AdminServiceAccountsPage />);
    press("Add service account");
    const drawer = within(screen.getByRole("dialog"));
    const submit = drawer.getByRole("button", { name: "Add service account" });
    expect(submit).toBeDisabled();
    type(/^Name/, " Build ");
    type(/^Description/, " x ");
    type(/^Used in/, "staging");
    fireEvent.click(drawer.getByRole("checkbox", { name: "Manage webhooks" }));
    fireEvent.click(submit);
    expect(await drawer.findByRole("alert")).toHaveTextContent("Name is taken");
    fireEvent.click(submit);
    await closed();
    expect(m.create).toHaveBeenLastCalledWith({
      name: "Build",
      description: "x",
      environment: "staging",
      scopes: ["webhooks:manage"],
    });
  });

  it("edits an account without its permissions", async () => {
    m.list.mockResolvedValue({ items: [account({ description: null })] });
    renderWithProviders(<AdminServiceAccountsPage />);
    await chooseRowAction("Edit");
    expect(screen.queryByRole("checkbox")).toBeNull();
    press("Save changes");
    await closed();
    expect(m.update).toHaveBeenCalledWith("a1", {
      name: "Nightly import",
      description: null,
      environment: "ci",
    });
  });

  it("turns an account off after a question", async () => {
    m.deactivate.mockRejectedValueOnce(apiError(500, "Not changed"));
    renderWithProviders(<AdminServiceAccountsPage />);
    await chooseRowAction("Turn off");
    expect(
      screen.getByText(/All its tokens stop working at once/),
    ).toBeInTheDocument();
    press("Turn off");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not changed");
    press("Turn off");
    await closed();
    expect(m.deactivate).toHaveBeenLastCalledWith("a1");
  });

  it("turns an account on again and shows a failure", async () => {
    m.list.mockResolvedValue({ items: [account({ is_active: false })] });
    m.reactivate.mockRejectedValueOnce(apiError(500, "Not changed"));
    renderWithProviders(<AdminServiceAccountsPage />);
    await chooseRowAction("Turn on");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not changed");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await chooseRowAction("Turn on");
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
    expect(m.reactivate).toHaveBeenLastCalledWith("a1");
  });
});

describe("tokens", () => {
  const open = async () => {
    fireEvent.click(await screen.findByText("Nightly import"));
    await screen.findByText("Main");
  };

  it("lists active tokens first and shows what the account may do", async () => {
    renderWithProviders(<AdminServiceAccountsPage />);
    await open();
    const items = within(screen.getByRole("dialog")).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Main");
    expect(items[0]).toHaveTextContent("Never used");
    expect(items[1]).toHaveTextContent("Revoked");
    expect(within(items[1]).queryByRole("button")).toBeNull();
    expect(
      within(screen.getByRole("dialog")).getByText("Change documents"),
    ).toBeInTheDocument();
    press("Close");
    await closed();
  });

  it("shows errors and an empty list, and adds nothing to an account that is off", async () => {
    m.list.mockResolvedValue({
      items: [account({ is_active: false, scopes: [] })],
    });
    m.tokens.mockRejectedValueOnce(apiError(500, "Tokens are down"));
    m.tokens.mockResolvedValueOnce({});
    renderWithProviders(<AdminServiceAccountsPage />);
    await chooseRowAction("Tokens");
    expect(await screen.findByText("Tokens are down")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("No tokens")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add token" })).toBeNull();
  });

  it("adds a token and shows it once", async () => {
    m.createToken
      .mockRejectedValueOnce(new StepUpCancelledError())
      .mockRejectedValueOnce(apiError(500, "Not created"))
      .mockResolvedValue({ ...token(), raw_token: "svc_secret" });
    renderWithProviders(<AdminServiceAccountsPage />);
    await open();
    press("Add token");
    expect(screen.getByRole("button", { name: "Add token" })).toBeDisabled();
    type(/^Name/, " Laptop ");
    press("Add token");
    await waitFor(() => expect(m.createToken).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Add token" })).toBeEnabled(),
    );
    expect(screen.queryByRole("alert")).toBeNull();
    press("Add token");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not created");
    press("Add token");
    expect(await screen.findByText("svc_secret")).toBeInTheDocument();
    expect(m.createToken).toHaveBeenLastCalledWith("a1", { name: "Laptop" });
    press("I have saved it");
    expect(screen.queryByText("svc_secret")).toBeNull();
    expect(await screen.findByText("Main")).toBeInTheDocument();
  });

  it("replaces a token after a warning", async () => {
    m.rotateToken.mockResolvedValue({ ...token(), raw_token: "svc_new" });
    renderWithProviders(<AdminServiceAccountsPage />);
    await open();
    await chooseRowAction("Replace token", "Main");
    expect(screen.getByText(/old one stops working/)).toBeInTheDocument();
    press("Replace token");
    expect(await screen.findByText("svc_new")).toBeInTheDocument();
    expect(m.rotateToken).toHaveBeenCalledWith("a1", "t1");
  });

  it("revokes a token after a question", async () => {
    m.revokeToken.mockRejectedValueOnce(apiError(500, "Not revoked"));
    renderWithProviders(<AdminServiceAccountsPage />);
    await open();
    await chooseRowAction("Revoke token", "Main");
    press("Cancel");
    await chooseRowAction("Revoke token", "Main");
    press("Revoke token");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not revoked");
    press("Revoke token");
    await waitFor(() => expect(m.tokens).toHaveBeenCalledTimes(2));
    expect(m.revokeToken).toHaveBeenLastCalledWith("a1", "t1");
    expect(await screen.findByText("Main")).toBeInTheDocument();
  });
});
