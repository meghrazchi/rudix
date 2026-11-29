import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConnectorsPage } from "@/components/connectors/ConnectorsPage";

const mockApi = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock("@/lib/api/connector-providers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/connector-providers")>()),
  listProviders: async () => ({
    items: [{ key: "confluence", display_name: "Confluence" }],
    total: 1,
  }),
}));
vi.mock("@/lib/api/connectors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/connectors")>()),
  listConnectorConnections: async () => ({
    items: [
      {
        id: "conn-1",
        provider_key: "confluence",
        provider: { key: "confluence", display_name: "Confluence" },
        display_name: "Engineering Confluence",
        external_account_id: "site-1",
        collection_id: null,
        status: "active",
        auth_config: {},
        last_sync_at: null,
        error_message: null,
        source_count: 0,
        indexed_document_count: 0,
        sync_job_count: 0,
        created_at: "2026-11-01T00:00:00Z",
        updated_at: "2026-11-01T00:00:00Z",
      },
    ],
    total: 1,
  }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockApi.push }),
}));
vi.mock("@/components/help/ContextualHelpLink", () => ({
  ContextualHelpLink: () => null,
}));
vi.mock("@/components/onboarding/OnboardingCtaBanner", () => ({
  OnboardingCtaBanner: () => null,
}));

describe("ConnectorsPage row actions", () => {
  it("opens the connection details from its row", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <ConnectorsPage />
      </QueryClientProvider>,
    );

    await userEvent.click(
      await screen.findByRole("button", {
        name: "View details for Engineering Confluence",
      }),
    );

    expect(mockApi.push).toHaveBeenCalledWith("/connectors/conn-1");
  });
});
