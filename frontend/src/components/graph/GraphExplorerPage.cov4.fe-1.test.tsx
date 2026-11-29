import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { GraphExplorerPage } from "@/components/graph/GraphExplorerPage";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ getGraphStats: vi.fn() }));

vi.mock("@/lib/api/graph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/graph")>()),
  getGraphStats: () => api.getGraphStats(),
  listGraphEntities: () => new Promise(() => undefined),
  listGraphRelationships: () => new Promise(() => undefined),
}));

describe("GraphExplorerPage malformed stats", () => {
  it("shows a non-numeric total as served", async () => {
    api.getGraphStats.mockResolvedValue({
      total_entities: "unknown-total",
      total_relations: 1200,
      avg_confidence: null,
      low_confidence_count: 0,
      entities_by_type: [],
      graph_available: true,
    });
    renderWithProviders(<GraphExplorerPage />);

    expect(await screen.findByText("unknown-total")).toBeInTheDocument();
    expect(screen.getByText((1200).toLocaleString())).toBeInTheDocument();
  });
});
