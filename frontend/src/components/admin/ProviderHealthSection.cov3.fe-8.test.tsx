import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ProviderHealthSection } from "@/components/admin/ProviderHealthSection";

const getSnapshot = vi.hoisted(() => vi.fn(async () => null));

vi.mock("@/lib/api/provider-observability", () => ({
  getProviderObservabilitySnapshot: getSnapshot,
}));

describe("ProviderHealthSection without a snapshot", () => {
  it("renders nothing", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { container } = render(
      <QueryClientProvider client={client}>
        <ProviderHealthSection
          timeRange={{ from: "2026-05-15", to: "2026-06-13" }}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(getSnapshot).toHaveBeenCalledWith({
      from: "2026-05-15",
      to: "2026-06-13",
    });
  });
});
