import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AdminSourceHealthPage } from "@/components/admin/AdminSourceHealthPage";

const detail = vi.hoisted(() => vi.fn(async () => null));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { userId: "u", role: "admin", organizationId: "o" },
    },
  }),
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    isLoading: false,
    hasAnyPermission: () => true,
    hasAllPermissions: () => true,
    hasPermission: () => true,
  }),
}));
vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: () => null,
}));
vi.mock("@/lib/api/source-health", () => ({
  getSourceHealthSummary: vi.fn(async () => null),
  getSourceHealthCharts: vi.fn(async () => null),
  listSourceHealth: vi.fn(async () => ({
    rows: [
      {
        source_type: "file",
        source_id: "doc-1",
        source_name: "handbook.pdf",
        connector_name: null,
        collection_name: null,
        owner_id: "user-1",
        owner_name: null,
        status: "indexed",
        last_indexed_at: null,
        last_updated_at: null,
        freshness: "fresh",
        trust_status: null,
        ocr_quality: null,
        review_status: null,
        missing_metadata: false,
        available_actions: ["view_error"],
      },
    ],
    total: 1,
    page: 1,
    page_size: 25,
  })),
  getSourceHealthError: detail,
  exportSourceHealth: vi.fn(),
}));

describe("AdminSourceHealthPage drawer without detail", () => {
  it("leaves the drawer body empty", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminSourceHealthPage />
      </QueryClientProvider>,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "View error" }),
    );
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(detail).toHaveBeenCalledWith("file", "doc-1");
    expect(within(dialog).getByText("Source error detail")).toBeInTheDocument();
    expect(within(dialog).queryByText("handbook.pdf")).toBeNull();
    expect(
      within(dialog).queryByText("No error details recorded for this source."),
    ).toBeNull();
  });
});
