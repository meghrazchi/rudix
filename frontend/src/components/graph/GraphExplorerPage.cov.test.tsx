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
    // initials: two words, hyphenated, single token, no tokens
    expect(screen.getByText("AC")).toBeInTheDocument();
    expect(screen.getByText("AL")).toBeInTheDocument();
    expect(screen.getByText("SO")).toBeInTheDocument();
    expect(screen.getByText("G")).toBeInTheDocument();
    // confidence formatting and null placeholder
    expect(screen.getAllByText("95%").length).toBeGreaterThan(0);
    // invalid date falls back to the raw value; null renders an em dash
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    // badges by type with colour classes
    expect(
      screen.getByText("Organization", { selector: "span" }).className,
    ).toContain("sky");
    expect(
      screen.getByText("Person", { selector: "span" }).className,
    ).toContain("emerald");
    expect(
      screen.getByText("Vendor", { selector: "span" }).className,
    ).toContain("amber");
    expect(
      screen.getByText("Customer", { selector: "span" }).className,
    ).toContain("amber");
    expect(
      screen.getByText("Policy", { selector: "span" }).className,
    ).toContain("violet");
    expect(
      screen.getByText("Contract", { selector: "span" }).className,
    ).toContain("violet");
    expect(
      screen.getByText("Gadget", { selector: "span" }).className,
    ).toContain("slate");
    expect(
      screen.getByText("Entity", { selector: "span" }),
    ).toBeInTheDocument();
    // links encode the entity id
    expect(screen.getByRole("link", { name: "ana-lopez" })).toHaveAttribute(
      "href",
      "/graph/entities/e%2F2",
    );
    const nullRow = rows.find((row) => within(row).queryByText("ana-lopez"));
    expect(within(nullRow as HTMLElement).getAllByText("—").length).toBe(4);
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
    expect(screen.getByText(/Page 1 of 3/)).toBeInTheDocument();

    await userEvent.click(next);
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 20, limit: 20 }),
      ),
    );
    expect(await screen.findByText(/Page 2 of 3/)).toBeInTheDocument();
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
    await userEvent.type(screen.getByLabelText("Minimum confidence"), "5");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ min_confidence: 1 }),
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() =>
      expect(mockedEntities).toHaveBeenLastCalledWith(
        expect.objectContaining({ min_confidence: undefined }),
      ),
    );
    expect(screen.getByLabelText("Minimum confidence")).toHaveValue(null);
  });

  it("empty-state action clears the filters", async () => {
    mockedEntities.mockResolvedValue(entityPage([], 0));
    renderWithProviders(<GraphExplorerPage />);
    await screen.findByText("No graph entities found");
    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    expect(mockedEntities).toHaveBeenCalled();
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
      await screen.findByRole("button", { name: "Relationships" }),
    );

    expect(await screen.findByText("from 0-0")).toBeInTheDocument();
    expect(screen.getByText("from 0-0")).toHaveAttribute(
      "href",
      "/graph/entities/from%200-0",
    );
    expect(screen.getAllByText("70%").length).toBe(1);
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);

    const panel = screen.getByText("Relationship type").closest("section")!;
    await userEvent.type(within(panel).getByPlaceholderText("OWNS"), " OWNS ");
    await userEvent.type(within(panel).getByPlaceholderText("0.75"), "9");
    await userEvent.click(
      within(panel).getByRole("button", { name: "Filter" }),
    );
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({
          rel_type: "OWNS",
          min_confidence: 1,
          skip: 0,
        }),
      ),
    );

    await userEvent.click(within(panel).getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 20 }),
      ),
    );
    expect(await screen.findByText("from 20-0")).toBeInTheDocument();
    await userEvent.click(
      within(panel).getByRole("button", { name: "Previous" }),
    );
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({ skip: 0 }),
      ),
    );

    await userEvent.click(within(panel).getByRole("button", { name: "Reset" }));
    await waitFor(() =>
      expect(mockedRelationships).toHaveBeenLastCalledWith(
        expect.objectContaining({
          rel_type: undefined,
          min_confidence: undefined,
        }),
      ),
    );
    expect(within(panel).getByPlaceholderText("OWNS")).toHaveValue("");
  });

  it("clears relationship filters from the empty state", async () => {
    mockedEntities.mockResolvedValue(entityPage([], 0));
    mockedRelationships.mockResolvedValue({
      items: [],
      total: 0,
      skip: 0,
      limit: 20,
      has_more: false,
    } as never);
    renderWithProviders(<GraphExplorerPage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Relationships" }),
    );
    const clear = await screen.findAllByRole("button", {
      name: "Clear filters",
    });
    await userEvent.click(clear[clear.length - 1]);
    expect(mockedRelationships).toHaveBeenCalled();
  });
});
