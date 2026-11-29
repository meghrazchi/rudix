import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFeatureFlagsPage } from "@/components/admin/AdminFeatureFlagsPage";

const api = vi.hoisted(() => ({
  list: vi.fn(),
  set: vi.fn(),
  clear: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "admin@example.com",
        organizationId: "org-1",
        organizationName: "Org 1",
        role: "admin",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/feature-flags", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/feature-flags")>()),
  listAdminFeatureFlags: () => api.list(),
  setAdminFeatureFlag: (name: string, body: unknown) => api.set(name, body),
  clearAdminFeatureFlag: (name: string) => api.clear(name),
}));

const flag = {
  name: "agents",
  enabled: false,
  env_default: false,
  has_org_override: false,
  override_enabled: null,
  override_reason: null,
  overridden_by_user_id: null,
  overridden_at: null,
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminFeatureFlagsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ organization_id: "org-1", flags: [flag] });
});

describe("AdminFeatureFlagsPage enable flow", () => {
  it("confirms an enable without a reason and shows progress", async () => {
    const user = userEvent.setup();
    api.set.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Enable" }));
    expect(
      screen.getByRole("heading", { name: 'Enable "Agentic mode"' }),
    ).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: "Confirm" });
    expect(confirm.className).toContain("bg-emerald-600");

    await user.click(confirm);

    expect(api.set).toHaveBeenCalledWith("agents", {
      enabled: true,
      reason: null,
    });
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Enable" })).toBeDisabled();
  });

  it("keeps the dialog open and reports a failed override", async () => {
    const user = userEvent.setup();
    api.set.mockRejectedValue(new Error("Override rejected"));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Enable" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Override rejected")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: 'Enable "Agentic mode"' }),
    ).toBeInTheDocument();
  });

  it("renders an empty table when no payload is returned", async () => {
    api.list.mockResolvedValue(null);
    renderPage();
    expect(
      await screen.findByRole("columnheader", { name: "Flag" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Enable" })).toBeNull();
  });
});
