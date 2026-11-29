import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentGraphInsightsPanel } from "@/components/documents/DocumentGraphInsightsPanel";

const getDocumentGraphInsights = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/graph", () => ({
  getDocumentGraphInsights: (...args: unknown[]) =>
    getDocumentGraphInsights(...args),
}));

describe("DocumentGraphInsightsPanel empty response", () => {
  it("renders nothing when a completed extraction returns no data", async () => {
    getDocumentGraphInsights.mockResolvedValue(null);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { container } = render(
      <QueryClientProvider client={client}>
        <DocumentGraphInsightsPanel
          documentId="doc-1"
          graphExtractionStatus="completed"
          canReindex={false}
          isReindexPending={false}
          onReindexGraph={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(getDocumentGraphInsights).toHaveBeenCalled();
  });
});
