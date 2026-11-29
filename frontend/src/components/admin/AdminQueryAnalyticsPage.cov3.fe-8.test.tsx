import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminQueryAnalyticsPage } from "@/components/admin/AdminQueryAnalyticsPage";

const summary = vi.hoisted(() => vi.fn(async () => null));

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
vi.mock("@/lib/api/query-analytics", () => ({
  buildQueryAnalyticsExportUrl: () => "/export",
  getQueryAnalyticsSummary: summary,
  getQueryAnalyticsTrends: vi.fn(async () => ({ points: [] })),
  listKnowledgeGaps: vi.fn(async () => ({ items: [], total: 0 })),
  updateKnowledgeGap: vi.fn(),
  convertKnowledgeGap: vi.fn(),
  detectKnowledgeGaps: vi.fn(),
}));

describe("AdminQueryAnalyticsPage without a summary", () => {
  it("omits the summary cards", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminQueryAnalyticsPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(summary).toHaveBeenCalled();
    expect(screen.queryByText("Total queries")).toBeNull();
    expect(screen.queryByText(/Query analytics is disabled/)).toBeNull();
  });
});
