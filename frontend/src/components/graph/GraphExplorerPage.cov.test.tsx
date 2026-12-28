import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GraphExplorerPage } from "@/components/graph/GraphExplorerPage";
import {
  getGraphStats,
  listGraphEntities,
  listGraphRelationships,
} from "@/lib/api/graph";
import { renderWithProviders } from "@/test/render";

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

vi.mock("@/lib/api/graph", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/api/graph")>("@/lib/api/graph");
  return {
    ...actual,
    getGraphStats: vi.fn(),
    listGraphEntities: vi.fn(),
    listGraphRelationships: vi.fn(),
  };
});

const mockedStats = vi.mocked(getGraphStats);
const mockedEntities = vi.mocked(listGraphEntities);
const mockedRelationships = vi.mocked(listGraphRelationships);

function entity(overrides: Record<string, unknown> = {}) {
  return {
    entity_id: "e-1",
    entity_type: "Vendor",
    canonical_name: "Acme Corp",
    normalized_name: "acme corp",
    aliases: ["Acme", "ACME Inc", "Acme Ltd", "Fourth"],
    alias_count: 4,
    workspace_id: "ws",
    external_source_id: "src",
    resolution_status: "verified",
    resolution_confidence: 0.9,
    confidence: 0.95,
    last_updated_at: "2026-06-14T10:00:00Z",
    evidence_count: 2,
    related_document_count: 1,
    ...overrides,
  };
}

function entityPage(items: unknown[], total: number, skip = 0) {
  return {
    items,
    total,
    skip,
    limit: 20,
    query: null,
    entity_type: null,
    min_confidence: null,
    source_document_id: null,
    source_connector: null,
    rel_type: null,
    relationship_direction: "both" as const,
  } as never;
}

function relation(overrides: Record<string, unknown> = {}) {
  return {
    relation_id: "r-1",
    from_entity_id: "a b",
    to_entity_id: "c/d",
    rel_type: "OWNS",
    confidence: 0.7,
    status: "verified",
    ...overrides,
  };
}

describe("GraphExplorerPage coverage", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/graph");
    mockedStats.mockReset();
    mockedEntities.mockReset();
    mockedRelationships.mockReset();
    mockedStats.mockResolvedValue({
      total_entities: 1500,
      total_relations: 3,
      avg_confidence: null,
      low_confidence_count: 0,
      entities_by_type: [],
      graph_available: true,
    } as never);
  });

  it("formats every entity row variant", async () => {
    mockedEntities.mockResolvedValue(
      entityPage(
        [
          entity(),
          entity({
            entity_id: "e/2",
            canonical_name: "ana-lopez",
            entity_type: "Person",
            aliases: [],
            confidence: null,
            last_updated_at: null,
            resolution_status: null,
          }),
          entity({
            entity_id: "e-3",
            canonical_name: "---",
            entity_type: "Organization",
            last_updated_at: "not-a-date",
          }),
          entity({
            entity_id: "e-4",
            canonical_name: "Solo",
            entity_type: "Policy",
          }),
          entity({
            entity_id: "e-5",
            canonical_name: "Contract X",
            entity_type: "Contract",
          }),
          entity({
            entity_id: "e-6",
            canonical_name: "Cust",
            entity_type: "Customer",
          }),
          entity({
            entity_id: "e-7",
            canonical_name: "Weird Thing",
            entity_type: "Gadget",
          }),
          entity({
            entity_id: "e-8",
            canonical_name: "Untyped",
            entity_type: "  ",
          }),
        ],
        8,
      ),
    );
    renderWithProviders(<GraphExplorerPage />);

    const rows = await screen.findAllByRole("row");
    expect(rows.length).toBe(9);

    // aliases: first three only
    expect(
      screen.getAllByText("Acme, ACME Inc, Acme Ltd").length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/Fourth/)).not.toBeInTheDocument();
    // confidence, and an invalid date as served
    expect(screen.getAllByText("95%").length).toBeGreaterThan(0);
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    // known types are translated, others stay, a missing one is an entity
    const cells = (name: string) =>
      within(screen.getByRole("link", { name }).closest("tr")!)
        .getAllByRole("cell")
        .map((cell) => cell.textContent);
    expect(cells("Weird Thing")[1]).toBe("Gadget");
    expect(cells("Untyped")[1]).toBe("Entity");
    expect(cells("---")[1]).toBe("Organization");
    // links encode the entity id
    expect(screen.getByRole("link", { name: "ana-lopez" })).toHaveAttribute(
      "href",
      "/graph/entities/e%2F2",
    );
    expect(cells("ana-lopez")).toEqual([
      "ana-lopez",
      "Person",
      "-",
      "2",
      "1",
      "-",
    ]);
  });

  it("pages through entities with previous and next", async () => {
    const page = (skip: number) =>
      entityPage(
        Array.from({ length: 20 }, (_, i) =>
          entity({
            entity_id: `e-${skip + i}`,
            canonical_name: `N${skip + i}`,
          }),
        ),
        45,
        skip,
      );
    mockedEntities.mockImplementation(async (params?: { skip?: number }) =>
      page(params?.skip ?? 0),
    );
    renderWithProviders(<GraphExplorerPage />);

    const next = await screen.findByRole("button", { name: "Next" });
    const prev = screen.getByRole("button", { name: "Previous" });
    expect(prev).toBeDisabled();
    expect(screen.getByText("Showing 20 of 45 entities")).toBeInTheDocument();

    await userEvent.click(next);
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 20, limit: 20 }),
      ),
    );
    expect(await screen.findByText("N20")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 0 }),
      ),
    );
  });

  it("clamps confidence filters and resets all entity filters", async () => {
    mockedEntities.mockResolvedValue(entityPage([entity()], 1));
    renderWithProviders(<GraphExplorerPage />);
    await screen.findByText("Acme Corp");
    await userEvent.click(screen.getByRole("button", { name: "Filters" }));
    await userEvent.type(screen.getByLabelText("Minimum confidence"), "5");
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ min_confidence: 1 }),
      ),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ min_confidence: undefined }),
      ),
    );
    if (!screen.queryByLabelText("Minimum confidence"))
      await userEvent.click(screen.getByRole("button", { name: "Filters" }));
    expect(screen.getByLabelText("Minimum confidence")).toHaveValue(null);
  });

  it("offers to clear the filters only when there are any", async () => {
    mockedEntities.mockResolvedValue(entityPage([], 0));
    renderWithProviders(<GraphExplorerPage />);
    await screen.findByText("No graph entities found");
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();

    await userEvent.type(screen.getByLabelText("Search"), "x");
    // One in the bar, one as the next step of the empty result.
    const clear = screen.getAllByRole("button", { name: "Clear filters" });
    expect(clear).toHaveLength(2);
    await userEvent.click(clear[1]!);
    expect(screen.getByLabelText("Search")).toHaveValue("");
  });

  it("retries after a non-forbidden error", async () => {
    mockedEntities.mockRejectedValueOnce(new Error("graph down"));
    mockedEntities.mockResolvedValue(entityPage([entity()], 1));
    renderWithProviders(<GraphExplorerPage />);
    const retry = await screen.findByRole("button", { name: /retry/i });
    await userEvent.click(retry);
    expect(await screen.findByText("Acme Corp")).toBeInTheDocument();
  });

  it("applies, paginates and resets relationship filters", async () => {
    mockedEntities.mockResolvedValue(entityPage([], 0));
    const relPage = (skip: number) => ({
      items: Array.from({ length: 2 }, (_, i) =>
        relation({
          relation_id: i === 0 ? null : `r-${skip}-${i}`,
          from_entity_id: `from ${skip}-${i}`,
          status: i === 0 ? null : "verified",
          confidence: i === 0 ? null : 0.7,
        }),
      ),
      total: 5,
      skip,
      limit: 20,
      has_more: skip === 0,
    });
    mockedRelationships.mockImplementation(
      async (params?: { skip?: number }) => relPage(params?.skip ?? 0) as never,
    );
    renderWithProviders(<GraphExplorerPage />);
    await userEvent.click(
      await screen.findByRole("tab", { name: "Relationships" }),
    );

    expect(await screen.findByText("from 0-0")).toBeInTheDocument();
    expect(screen.getByText("from 0-0")).toHaveAttribute(
      "href",
      "/graph/entities/from%200-0",
    );
    expect(screen.getAllByText("70%").length).toBe(1);
    expect(screen.getAllByText("-").length).toBeGreaterThan(0);

    await userEvent.type(screen.getByLabelText("Relationship type"), " OWNS ");
    await userEvent.type(screen.getByLabelText("Minimum confidence"), "9");
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({
          rel_type: "OWNS",
          min_confidence: 1,
          skip: 0,
        }),
      ),
    );

    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 20 }),
      ),
    );
    expect(await screen.findByText("from 20-0")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 0 }),
      ),
    );

    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({
          rel_type: undefined,
          min_confidence: undefined,
        }),
      ),
    );
    expect(screen.getByLabelText("Relationship type")).toHaveValue("");
  });

  it("clears relationship filters from the empty state", async () => {
    window.history.replaceState(null, "", "/graph?tab=relationships");
    mockedRelationships.mockResolvedValue({
      items: [],
      total: 0,
      skip: 0,
      limit: 20,
      has_more: false,
    } as never);
    renderWithProviders(<GraphExplorerPage />);
    await screen.findByText("No relationships found");
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
    await userEvent.type(screen.getByLabelText("Relationship type"), "X");
    await userEvent.click(
      screen.getAllByRole("button", { name: "Clear filters" })[1]!,
    );
    expect(screen.getByLabelText("Relationship type")).toHaveValue("");
  });

  it("shows a failed relationship request with a retry", async () => {
    window.history.replaceState(null, "", "/graph?tab=relationships");
    mockedRelationships.mockRejectedValueOnce(new Error("graph down"));
    mockedRelationships.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<GraphExplorerPage />);
    expect(
      await screen.findByText("Relationships unavailable"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(
      await screen.findByText("Loading relationships…"),
    ).toBeInTheDocument();
  });
});
