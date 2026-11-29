import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentChunkingDiagnosticsPanel } from "@/components/documents/DocumentChunkingDiagnosticsPanel";

const api = vi.hoisted(() => ({
  getChunkingStrategyCatalog: vi.fn(),
  listChunkingProfiles: vi.fn(),
}));

vi.mock("@/lib/api/chunking-profiles", () => ({
  getChunkingStrategyCatalog: () => api.getChunkingStrategyCatalog(),
  listChunkingProfiles: () => api.listChunkingProfiles(),
}));

describe("DocumentChunkingDiagnosticsPanel empty catalog", () => {
  it("offers only the system profile when the catalog response is empty", async () => {
    api.getChunkingStrategyCatalog.mockResolvedValue(null);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <DocumentChunkingDiagnosticsPanel
          documentId="doc-1"
          detail={{ filename: "guide.pdf", language: "en" } as never}
          canReindex
          isReindexPending={false}
          chunkingIssueCount={0}
          onQueueReindex={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(screen.getByRole("combobox")).toHaveValue("system"),
    );
    expect(
      screen.getAllByRole("option").map((option) => option.textContent),
    ).toEqual(["System default"]);
    expect(
      screen.getByText("Queueing document doc-1 with System default."),
    ).toBeInTheDocument();
    expect(api.listChunkingProfiles).not.toHaveBeenCalled();
  });
});
