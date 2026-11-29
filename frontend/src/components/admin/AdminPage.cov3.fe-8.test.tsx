import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminPage } from "@/components/admin/AdminPage";

const analytics = vi.hoisted(() => vi.fn(async () => null));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  getUsageSummary: vi.fn(async () => ({
    totals: {
      input_tokens: 0,
      output_tokens: 0,
      cost_usd: 0,
      event_count: 0,
      avg_confidence: null,
      avg_latency_ms: null,
    },
    series: [],
  })),
  listAuditLogs: vi.fn(async () => ({ items: [], total: 0 })),
}));
vi.mock("@/lib/api/analytics", () => ({
  getAnalyticsSummary: analytics,
}));

describe("AdminPage without product analytics", () => {
  it("shows the section heading without totals", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(analytics).toHaveBeenCalled();
    expect(
      screen.getByText("Privacy-aware product analytics"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Loading product analytics")).toBeNull();
    expect(screen.queryByText("Analytics disabled")).toBeNull();
    expect(screen.queryByText(/^Updated /)).toBeNull();
  });
});
