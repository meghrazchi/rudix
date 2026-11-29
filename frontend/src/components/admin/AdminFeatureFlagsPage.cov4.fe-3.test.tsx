import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFeatureFlagsPage } from "@/components/admin/AdminFeatureFlagsPage";

const api = vi.hoisted(() => ({
  list: vi.fn(),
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
  setAdminFeatureFlag: vi.fn(),
  clearAdminFeatureFlag: (name: string) => api.clear(name),
}));

const overridden = {
  name: "agents",
  enabled: true,
  env_default: false,
  has_org_override: true,
  override_enabled: true,
  override_reason: "Pilot",
  overridden_by_user_id: "user-1",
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
  api.list.mockResolvedValue({ organization_id: "org-1", flags: [overridden] });
});

describe("AdminFeatureFlagsPage reset to default", () => {
  it("locks the row while the override is being cleared", async () => {
    const user = userEvent.setup();
    api.clear.mockReturnValue(new Promise(() => {}));
    renderPage();
    const reset = await screen.findByRole("button", {
      name: "Reset to default",
    });

    await user.click(reset);

    expect(api.clear).toHaveBeenCalledWith("agents");
    await waitFor(() => expect(reset).toBeDisabled());
    expect(screen.getByRole("button", { name: "Disable" })).toBeDisabled();
  });

  it("reports why an override could not be cleared", async () => {
    const user = userEvent.setup();
    api.clear.mockRejectedValue(new Error("Reset rejected"));
    renderPage();

    await user.click(
      await screen.findByRole("button", { name: "Reset to default" }),
    );

    expect(await screen.findByText("Reset rejected")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Reset to default" }),
    ).toBeEnabled();
  });
});
