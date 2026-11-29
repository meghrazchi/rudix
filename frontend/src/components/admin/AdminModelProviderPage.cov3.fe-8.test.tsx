import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminModelProviderPage } from "@/components/admin/AdminModelProviderPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "a@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: "admin",
      },
    },
  }),
}));
vi.mock("@/lib/api/model-provider-settings", () => ({
  getEffectiveModelProviderPolicy: vi.fn(async () => null),
  getModelProviderSettings: vi.fn(async () => null),
  updateModelProviderSettings: vi.fn(),
  resetModelProviderSettings: vi.fn(),
  listModelProviderChangeLog: vi.fn(async () => ({ items: [], total: 0 })),
}));

describe("AdminModelProviderPage without an effective policy", () => {
  it("omits the effective policy summary", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminModelProviderPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(client.isFetching()).toBe(0));
    await waitFor(() =>
      expect(screen.queryByText("Loading model provider settings")).toBeNull(),
    );
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByText("Effective policy")).toBeNull();
  });
});
