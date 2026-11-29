import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminObservabilityPage } from "@/components/admin/AdminObservabilityPage";

const snapshot = vi.hoisted(() => vi.fn(async () => null));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/observability", () => ({
  getObservabilitySnapshot: snapshot,
}));

describe("AdminObservabilityPage without a snapshot", () => {
  it("renders only the header when the endpoint returns nothing", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminObservabilityPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(snapshot).toHaveBeenCalled());
    expect(
      await screen.findByRole("button", { name: "Refresh" }),
    ).toBeEnabled();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  });
});
