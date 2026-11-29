import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminServiceAccountsPage } from "@/components/admin/AdminServiceAccountsPage";

const m = vi.hoisted(() => ({
  list: vi.fn(),
  deactivate: vi.fn(),
  reactivate: vi.fn(),
  listTokens: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => true }),
}));

vi.mock("@/lib/api/service-accounts", () => ({
  VALID_SCOPES: ["documents:read"],
  VALID_ENVIRONMENTS: ["production", "ci"],
  listServiceAccounts: () => m.list(),
  createServiceAccount: vi.fn(),
  updateServiceAccount: vi.fn(),
  deactivateServiceAccount: (id: string) => m.deactivate(id),
  reactivateServiceAccount: (id: string) => m.reactivate(id),
  listTokens: (id: string) => m.listTokens(id),
  createToken: vi.fn(),
  revokeToken: vi.fn(),
  rotateToken: vi.fn(),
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

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminServiceAccountsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  m.list.mockResolvedValue({ items: [account()], total: 1 });
  m.listTokens.mockResolvedValue({ items: [], total: 0 });
});

describe("AdminServiceAccountsPage remaining paths", () => {
  it("shows the message of a non-403 load failure", async () => {
    m.list.mockRejectedValue(new Error("Directory unavailable"));
    renderPage();
    expect(
      await screen.findByText("Directory unavailable"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Active accounts")).toBeNull();
  });

  it("treats a payload without items as no accounts", async () => {
    m.list.mockResolvedValue({ total: 0 });
    renderPage();
    expect(
      await screen.findByText(/No active service accounts/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Inactive accounts")).toBeNull();
  });

  it("leaves an account inactive when reactivation fails", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      items: [account({ is_active: false })],
      total: 1,
    });
    m.reactivate.mockRejectedValue(new Error("nope"));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Reactivate" }));
    await waitFor(() => expect(m.reactivate).toHaveBeenCalledWith("a1"));
    expect(await screen.findByRole("alert")).toHaveTextContent("nope");
    expect(screen.getByText("Inactive")).toBeInTheDocument();
    expect(m.list).toHaveBeenCalledTimes(1);
  });

  it("locks the confirmation dialog while deactivating", async () => {
    const user = userEvent.setup();
    m.deactivate.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Deactivate" }));
    const dialog = screen.getByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Deactivate" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Deactivating…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
  });

  it("closes the edit and token panels", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Tokens" }));
    await waitFor(() => expect(m.listTokens).toHaveBeenCalledWith("a1"));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });
});
