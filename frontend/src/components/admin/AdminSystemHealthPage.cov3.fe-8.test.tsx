import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminSystemHealthPage } from "@/components/admin/AdminSystemHealthPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/health", () => ({
  getHealth: vi.fn(async () => null),
  getReadiness: vi.fn(async () => null),
}));

describe("AdminSystemHealthPage without a health payload", () => {
  it("marks every dependency unavailable and the status unknown", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminSystemHealthPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getAllByText("Unknown")).toHaveLength(2));
    expect(screen.getAllByText("Updated: N/A")).toHaveLength(2);
    // Six dependencies in each of the two sections.
    expect(screen.getAllByText("Unavailable")).toHaveLength(12);
    expect(screen.getAllByText("Not reported by backend.")).toHaveLength(12);
  });
});
