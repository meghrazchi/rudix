import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GraphEntityDetailPage } from "@/components/graph/GraphEntityDetailPage";
import { GraphExplorerPage } from "@/components/graph/GraphExplorerPage";
import {
  getEntityNeighbors,
  getGraphEntity,
  getGraphStats,
  listGraphEntities,
  listGraphRelationships,
} from "@/lib/api/graph";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/graph", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/api/graph")>("@/lib/api/graph");
  return {
    ...actual,
    getEntityNeighbors: vi.fn(),
    getGraphEntity: vi.fn(),
    getGraphStats: vi.fn(),
    listGraphEntities: vi.fn(),
    listGraphRelationships: vi.fn(),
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
    expect(await screen.findByText("OWNS → entity-9")).toBeInTheDocument();
  });

  it("shows no neighbors when the neighbor request fails", async () => {
    vi.mocked(getGraphEntity).mockResolvedValue(detail([]));
    vi.mocked(getEntityNeighbors).mockRejectedValue(new Error("offline"));
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("No neighbors found")).toBeInTheDocument();
    expect(screen.getByText("Acme Corp")).toBeInTheDocument();
  });
});

describe("GraphExplorerPage fallbacks", () => {
  beforeEach(() => {
    vi.mocked(getGraphStats).mockResolvedValue({
      total_entities: 1,
      total_relations: 0,
      avg_confidence: null,
      low_confidence_count: 0,
      entities_by_type: [],
      graph_available: true,
    } as never);
    vi.mocked(listGraphRelationships).mockResolvedValue({
      items: [],
      total: 0,
    } as never);
  });

  it("labels an entity without a type with the neutral badge", async () => {
    vi.mocked(listGraphEntities).mockResolvedValue({
      items: [
        {
          entity_id: "e-1",
          entity_type: null,
          canonical_name: "Typeless",
          aliases: [],
          confidence: 0.5,
          last_updated_at: null,
          resolution_status: null,
          evidence_count: 0,
          related_document_count: 0,
        },
      ],
      total: 1,
      skip: 0,
      limit: 20,
    } as never);
    renderWithProviders(<GraphExplorerPage />);

    expect(await screen.findByText("Entity", { selector: "span" })).toHaveClass(
      "bg-slate-100",
    );
  });
});
