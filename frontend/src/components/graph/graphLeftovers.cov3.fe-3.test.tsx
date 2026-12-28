import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GraphEntityDetailPage } from "@/components/graph/GraphEntityDetailPage";
import { getEntityNeighbors, getGraphEntity } from "@/lib/api/graph";
import { renderWithProviders } from "@/test/render";

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

vi.mock("@/lib/api/graph", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/api/graph")>("@/lib/api/graph");
  return {
    ...actual,
    getEntityNeighbors: vi.fn(),
    getGraphEntity: vi.fn(),
  };
});

function detail(relationships: unknown) {
  return {
    entity: {
      entity_id: "entity-1",
      entity_type: "Vendor",
      canonical_name: "Acme Corp",
      confidence: 0.95,
      last_updated_at: "2026-06-14T10:00:00Z",
    },
    aliases: [],
    evidence: [],
    relationships,
    connected_documents: [],
    connected_entities: [],
    summary: {
      alias_count: 0,
      evidence_count: 0,
      relationship_count: 0,
      connected_document_count: 0,
      connected_entity_count: 0,
    },
  } as never;
}

beforeEach(() => {
  window.history.replaceState(null, "", "/graph/entities/entity-1");
  vi.mocked(getGraphEntity).mockReset();
  vi.mocked(getEntityNeighbors).mockReset();
  vi.mocked(getEntityNeighbors).mockResolvedValue([]);
});

describe("GraphEntityDetailPage fallbacks", () => {
  it("treats a missing relationship list as empty", async () => {
    vi.mocked(getGraphEntity).mockResolvedValue(detail(undefined));
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("No relationships")).toBeInTheDocument();
  });

  it("uses the target id of an outgoing relation to an unknown entity", async () => {
    vi.mocked(getGraphEntity).mockResolvedValue(
      detail([
        {
          relation_id: "rel-1",
          from_entity_id: "entity-1",
          to_entity_id: "entity-9",
          rel_type: "OWNS",
          confidence: 0.6,
          status: "verified",
          properties: {},
        },
      ]),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("OWNS")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Outgoing" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "entity-9" })).toBeInTheDocument();
  });

  it("shows no neighbors when the neighbor request fails", async () => {
    vi.mocked(getGraphEntity).mockResolvedValue(detail([]));
    vi.mocked(getEntityNeighbors).mockRejectedValue(new Error("offline"));
    window.history.replaceState(
      null,
      "",
      "/graph/entities/entity-1?tab=related",
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("No neighbors found")).toBeInTheDocument();
    expect(screen.getByText("Acme Corp")).toBeInTheDocument();
  });
});
