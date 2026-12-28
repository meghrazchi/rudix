import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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

const mockedNeighbors = vi.mocked(getEntityNeighbors);
const mockedEntity = vi.mocked(getGraphEntity);

function detail(overrides: Record<string, unknown> = {}) {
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
    relationships: [],
    connected_documents: [],
    connected_entities: [],
    summary: {
      alias_count: 0,
      evidence_count: 0,
      relationship_count: 0,
      connected_document_count: 0,
      connected_entity_count: 0,
    },
    ...overrides,
  } as never;
}

function relation(overrides: Record<string, unknown> = {}) {
  return {
    relation_id: "rel-1",
    from_entity_id: "entity-1",
    to_entity_id: "entity-2",
    rel_type: "OWNS",
    confidence: 0.6,
    status: "verified",
    properties: {},
    ...overrides,
  };
}

async function openTab(name: string) {
  await userEvent.click(
    screen.getByRole("tab", { name: new RegExp(`^${name}`) }),
  );
}

describe("GraphEntityDetailPage coverage", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/graph/entities/entity-1");
    mockedNeighbors.mockReset();
    mockedEntity.mockReset();
    mockedNeighbors.mockResolvedValue([]);
  });

  it("shows the loading state while the entity loads", () => {
    mockedEntity.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(screen.getByText("Loading entity…")).toBeInTheDocument();
  });

  it("shows the not-found state with a link back to the explorer", async () => {
    mockedEntity.mockResolvedValue(null as never);
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("Entity not found")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to the knowledge graph" }),
    ).toHaveAttribute("href", "/graph");
  });

  it("shows an error state and retries the request", async () => {
    mockedEntity.mockRejectedValueOnce(new Error("graph offline"));
    mockedEntity.mockResolvedValue(detail());
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(
      await screen.findByText("Graph entity unavailable"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Acme Corp")).toBeInTheDocument();
    expect(mockedEntity).toHaveBeenCalledTimes(2);
  });

  it("renders empty sections and fallbacks for a bare entity", async () => {
    mockedEntity.mockResolvedValue(
      detail({
        entity: {
          entity_id: "entity-1",
          entity_type: "  ",
          canonical_name: "Bare",
          confidence: null,
          last_updated_at: "garbage",
        },
      }),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(await screen.findByText("Bare")).toBeInTheDocument();
    expect(screen.getByText("garbage")).toBeInTheDocument();
    expect(screen.getByText("No relationships")).toBeInTheDocument();
    await openTab("Evidence");
    expect(screen.getByText("No source evidence")).toBeInTheDocument();
    await openTab("Documents");
    expect(screen.getByText("No connected documents")).toBeInTheDocument();
    await openTab("Related");
    expect(screen.getByText("No connected entities")).toBeInTheDocument();
    expect(await screen.findByText("No neighbors found")).toBeInTheDocument();
    await openTab("Aliases");
    expect(screen.getByText("No aliases")).toBeInTheDocument();
  });

  it("shows a dash for a missing update date", async () => {
    mockedEntity.mockResolvedValue(
      detail({
        entity: {
          entity_id: "entity-1",
          entity_type: "Vendor",
          canonical_name: "Dated",
          confidence: 0.5,
          resolution_status: "verified",
          last_updated_at: null,
        },
      }),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    await screen.findByText("Dated");
    expect(screen.getByText("Updated").nextSibling).toHaveTextContent("-");
    expect(screen.getByText("Status").nextSibling).toHaveTextContent(
      "verified",
    );
  });

  it("renders relationships in both directions with fallbacks", async () => {
    mockedEntity.mockResolvedValue(
      detail({
        relationships: [
          relation(),
          relation({
            relation_id: null,
            from_entity_id: "entity-3",
            to_entity_id: "entity-1",
            rel_type: "MANAGES",
            status: null,
            confidence: null,
            properties: { evidence_text: "Signed 2024" },
          }),
          relation({
            relation_id: "rel-3",
            from_entity_id: "entity-4",
            to_entity_id: "entity-1",
            rel_type: "USES",
            properties: { evidence_text: 42 },
          }),
        ],
        connected_entities: [
          {
            entity_id: "entity-2",
            canonical_name: "Beta Inc",
            entity_type: "Organization",
            relation_count: 1,
          },
          {
            entity_id: "entity-3",
            canonical_name: null,
            entity_type: null,
            relation_count: 2,
          },
        ],
        summary: {
          alias_count: 0,
          evidence_count: 4,
          relationship_count: 3,
          connected_document_count: 0,
          connected_entity_count: 2,
        },
      }),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    expect(
      await screen.findByRole("tab", { name: "Evidence 4" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: "Relationships 3" }),
    ).toBeInTheDocument();

    const row = (name: string) =>
      within(screen.getByRole("link", { name }).closest("tr")!);
    expect(row("Beta Inc").getByText("OWNS")).toBeInTheDocument();
    expect(
      row("Beta Inc").getByRole("img", { name: "Outgoing" }),
    ).toBeVisible();
    // incoming relation from an entity without a canonical name uses its id
    expect(row("entity-3").getByText("MANAGES")).toBeInTheDocument();
    expect(
      row("entity-3").getByRole("img", { name: "Incoming" }),
    ).toBeVisible();
    expect(row("entity-3").getByText("Signed 2024")).toBeInTheDocument();
    expect(row("entity-4").getByText("USES")).toBeInTheDocument();
    expect(screen.queryByText("42")).not.toBeInTheDocument();

    await openTab("Related");
    expect(screen.getByRole("link", { name: "entity-3" })).toHaveAttribute(
      "href",
      "/graph/entities/entity-3",
    );
    expect(screen.getByText("Organization · 1 relationship")).toBeVisible();
    expect(screen.getByText("Entity · 2 relationships")).toBeVisible();
  });

  it("applies the type and direction filters to the request", async () => {
    mockedEntity.mockResolvedValue(detail());
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    await screen.findByText("Acme Corp");
    await userEvent.type(
      screen.getByLabelText("Relationship type"),
      "  MANAGES ",
    );
    await userEvent.selectOptions(
      screen.getByLabelText("Relationship direction"),
      "in",
    );
    await waitFor(() =>
      expect(mockedEntity).toHaveBeenLastCalledWith("entity-1", {
        rel_type: "MANAGES",
        relationship_direction: "in",
        limit: 100,
      }),
    );
    await userEvent.selectOptions(
      screen.getByLabelText("Relationship direction"),
      "out",
    );
    expect(
      screen.getByRole("option", { name: "Outgoing" }),
    ).toBeInTheDocument();
  });

  it("renders aliases, documents and evidence with null fallbacks", async () => {
    mockedEntity.mockResolvedValue(
      detail({
        aliases: [
          {
            alias_id: "a1",
            alias_name: "Acme",
            source_document_id: null,
            page_number: null,
            evidence_text: null,
          },
          {
            alias_id: "a2",
            alias_name: "ACME Inc",
            source_document_id: "doc-9",
            page_number: 3,
            evidence_text: "Also known as ACME Inc",
          },
        ],
        connected_documents: [
          {
            document_id: "doc a",
            page_numbers: [],
            evidence_count: 1,
            source_connectors: [],
          },
          {
            document_id: "doc-2",
            page_numbers: [1, 4],
            evidence_count: 2,
            source_connectors: ["confluence", "jira"],
          },
        ],
        evidence: [
          {
            chunk_id: "chunk 1",
            source_document_id: "doc a",
            page_number: null,
            confidence: null,
            citation_text: null,
            evidence_text: null,
            citation_reference: null,
            source_connector: null,
            external_url: null,
          },
          {
            chunk_id: "chunk-2",
            source_document_id: "doc-2",
            page_number: 7,
            confidence: 0.8,
            citation_text: "Cited text",
            evidence_text: "Raw text",
            citation_reference: "Ref-1",
            source_connector: "confluence",
            external_url: "https://wiki.example.com/p/1",
          },
          {
            chunk_id: "chunk-3",
            source_document_id: "doc-3",
            page_number: 1,
            confidence: 0.5,
            citation_text: null,
            evidence_text: "Only raw text",
            citation_reference: null,
            source_connector: null,
            external_url: null,
          },
        ],
      }),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="ent/1" />);
    await screen.findByText("Acme Corp");

    await openTab("Aliases");
    expect(screen.getByText(/Also known as ACME Inc/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Document doc-9 · Page 3" }),
    ).toHaveAttribute(
      "href",
      "/documents/doc-9?back=%2Fgraph%2Fentities%2Fent%2F1",
    );

    await openTab("Documents");
    expect(screen.getByText("1 piece of evidence")).toBeInTheDocument();
    expect(
      screen.getByText("2 pieces of evidence · Pages 1, 4 · confluence, jira"),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Open document" })[0],
    ).toHaveAttribute(
      "href",
      "/documents/doc%20a?back=%2Fgraph%2Fentities%2Fent%2F1",
    );

    await openTab("Evidence");
    expect(screen.getByText("No excerpt")).toBeInTheDocument();
    expect(screen.getByText("Cited text")).toBeInTheDocument();
    expect(screen.queryByText("Raw text")).not.toBeInTheDocument();
    expect(screen.getByText("Only raw text")).toBeInTheDocument();
    expect(screen.getByText("Document doc a")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Ref-1 · Document doc-2 · Page 7 · Confidence 80% · confluence · https://wiki.example.com/p/1",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Open evidence" })[0],
    ).toHaveAttribute(
      "href",
      "/documents/doc%20a?chunk_id=chunk%201&back=%2Fgraph%2Fentities%2Fent%2F1",
    );
  });

  it("lists what is within reach and follows the chosen depth", async () => {
    mockedEntity.mockResolvedValue(detail());
    let resolveNeighbors: (value: never) => void = () => {};
    mockedNeighbors.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveNeighbors = resolve as never;
      }),
    );
    renderWithProviders(<GraphEntityDetailPage entityId="entity-1" />);
    await screen.findByText("Acme Corp");
    await openTab("Related");
    expect(
      await screen.findByText("Loading related entities…"),
    ).toBeInTheDocument();
    resolveNeighbors([
      {
        entity_id: "n-1",
        canonical_name: null,
        entity_type: null,
        confidence: null,
        rel_type: null,
        direction: null,
      },
      {
        entity_id: "n-2",
        canonical_name: "Gamma",
        entity_type: "Person",
        confidence: 0.5,
        rel_type: "KNOWS",
        direction: "out",
      },
      {
        entity_id: "n-3",
        canonical_name: "Delta",
        entity_type: "Person",
        confidence: null,
        rel_type: null,
        direction: "sideways",
      },
    ] as never);
    const bare = await screen.findByRole("link", { name: "n-1" });
    expect(bare.closest("li")).toHaveTextContent("n-1Entity");
    expect(
      screen.getByText("Person · KNOWS · Outgoing · Confidence 50%"),
    ).toBeInTheDocument();
    expect(screen.getByText("Person · sideways")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Steps"), "1");
    await waitFor(() =>
      expect(mockedNeighbors).toHaveBeenLastCalledWith("entity-1", {
        depth: 1,
        limit: 30,
      }),
    );
  });
});
