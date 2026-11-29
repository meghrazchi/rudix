import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminGraphObservabilityPage } from "@/components/admin/AdminGraphObservabilityPage";

const m = vi.hoisted(() => ({
  session: null as null | { role: string },
  snapshot: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { session: m.session },
  }),
}));
vi.mock("@/lib/api/graph-observability", () => ({
  getGraphObservabilitySnapshot: (q: unknown) => m.snapshot(q),
}));

function snap(over: Record<string, unknown> = {}) {
  return {
    generated_at: "2026-06-14T10:00:00.000Z",
    graph_enabled: true,
    neo4j_reachable: true,
    extraction: {
      total_runs: 4,
      succeeded: 3,
      failed: 1,
      running: 0,
      skipped: 0,
      success_rate: 0.5,
      telemetry_missing: false,
    },
    entities: {
      total_entities: 10,
      by_type: [
        { entity_type: "Company", count: 6, avg_confidence: 0.9 },
        { entity_type: "Person", count: 4, avg_confidence: null },
      ],
      avg_confidence: 0.9,
      low_confidence_count: 5,
      telemetry_missing: false,
    },
    relations: {
      total_relations: 5,
      avg_confidence: 0.88,
      low_confidence_count: 0,
      telemetry_missing: false,
    },
    queries: {
      graphrag_queries: 4,
      graphrag_failures: 1,
      failure_rate: 0.25,
      avg_expansion_size: null,
      avg_latency_ms: 210,
      p95_latency_ms: Number.NaN,
      fallback_to_rag: 1,
      fallback_rate: 0.25,
      cypher_failures: 1,
      cypher_failure_rate: 0.25,
      telemetry_missing: false,
    },
    thresholds: {
      extraction_failure_rate_max: 0.2,
      query_failure_rate_max: 0.1,
      graphrag_fallback_rate_max: 0.3,
      low_confidence_entity_rate_max: 0.3,
      query_latency_ms_max: 2000.4,
    },
    alerts: [],
    trends: [],
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AdminGraphObservabilityPage />
    </QueryClientProvider>,
  );
}

const card = (name: string) =>
  screen.getByRole("heading", { name }).closest("article") as HTMLElement;

beforeEach(() => {
  vi.clearAllMocks();
  m.session = { role: "admin" };
  m.snapshot.mockResolvedValue(snap());
});

describe("AdminGraphObservabilityPage cov2", () => {
  it("renders degraded badges and fallback placeholders", async () => {
    renderPage();
    await screen.findByText("Company");
    expect(within(card("Extraction runs")).getByText("Degraded")).toHaveClass(
      "bg-rose-100",
    );
    expect(
      within(card("Entity quality")).getByText("Degraded"),
    ).toBeInTheDocument();
    expect(
      within(card("GraphRAG queries")).getByText("Degraded"),
    ).toBeInTheDocument();
    expect(
      within(card("Relation quality")).getByText("Connected"),
    ).toBeInTheDocument();
    expect(within(card("GraphRAG queries")).getAllByText("—").length).toBe(2);
    expect(screen.getByText("avg conf 0.90")).toBeInTheDocument();
    expect(
      screen.getByText("Neo4j Enterprise Graph is connected and operational."),
    ).toBeInTheDocument();
    expect(screen.getByText("2,000")).toBeInTheDocument();
    expect(screen.getByText(/No trend telemetry/)).toBeInTheDocument();
  });

  it("renders healthy badges and trend rows", async () => {
    m.snapshot.mockResolvedValue(
      snap({
        extraction: {
          total_runs: 4,
          succeeded: 4,
          failed: 0,
          running: 0,
          skipped: 0,
          success_rate: 1,
          telemetry_missing: false,
        },
        entities: {
          total_entities: 10,
          by_type: [],
          avg_confidence: 0.9,
          low_confidence_count: 0,
          telemetry_missing: false,
        },
        queries: { ...snap().queries, failure_rate: 0 },
        trends: Array.from({ length: 9 }, (_, i) => ({
          day: `2026-06-${String(i + 1).padStart(2, "0")}`,
          extraction_runs: 1,
          extraction_failure_rate: 0.1,
          graphrag_queries: 1,
          graphrag_failure_rate: null,
          fallback_rate: 0,
          avg_latency_ms: 100,
          cypher_failures: i,
        })),
      }),
    );
    renderPage();
    await screen.findByText("Day");
    expect(within(card("Extraction runs")).getByText("Healthy")).toHaveClass(
      "bg-emerald-100",
    );
    expect(
      within(card("Entity quality")).getByText("Healthy"),
    ).toBeInTheDocument();
    expect(
      within(card("GraphRAG queries")).getByText("Healthy"),
    ).toBeInTheDocument();
    // only the most recent seven trend rows render
    expect(screen.getAllByText(/^Jun \d+$/)).toHaveLength(7);
    expect(screen.queryByText("Jun 1")).toBeNull();
    expect(screen.getByText("Jun 9")).toBeInTheDocument();
  });

  it("renders missing telemetry notices on every card", async () => {
    m.snapshot.mockResolvedValue(
      snap({
        extraction: {
          ...snap().extraction,
          success_rate: null,
          telemetry_missing: true,
        },
        entities: {
          ...snap().entities,
          total_entities: 0,
          telemetry_missing: true,
        },
        relations: { ...snap().relations, telemetry_missing: true },
        queries: {
          ...snap().queries,
          failure_rate: null,
          telemetry_missing: true,
        },
      }),
    );
    renderPage();
    await screen.findByText(/No extraction run telemetry/);
    expect(screen.getByText(/No entity telemetry/)).toBeInTheDocument();
    expect(screen.getByText(/No relation telemetry/)).toBeInTheDocument();
    expect(screen.getByText(/No GraphRAG query telemetry/)).toBeInTheDocument();
    expect(
      within(card("Relation quality")).getByText("No data"),
    ).toBeInTheDocument();
    expect(
      within(card("Entity quality")).getByText("No data"),
    ).toBeInTheDocument();
    expect(
      within(card("Extraction runs")).getByText("No data"),
    ).toBeInTheDocument();
  });

  it("shows entity status without data when no entities exist", async () => {
    m.snapshot.mockResolvedValue(
      snap({
        entities: {
          total_entities: 0,
          by_type: [],
          avg_confidence: null,
          low_confidence_count: 0,
          telemetry_missing: false,
        },
      }),
    );
    renderPage();
    await screen.findByText("Entity quality");
    expect(
      within(card("Entity quality")).getByText("No data"),
    ).toBeInTheDocument();
  });

  it("renders status banners for disabled and unreachable graphs", async () => {
    m.snapshot.mockResolvedValue(snap({ graph_enabled: false }));
    const first = renderPage();
    await screen.findByText(/Enterprise Graph is disabled/);
    first.unmount();
    m.snapshot.mockResolvedValue(snap({ neo4j_reachable: false }));
    renderPage();
    await screen.findByText(/currently unreachable/);
  });

  it("renders critical and warning alerts", async () => {
    m.snapshot.mockResolvedValue(
      snap({
        alerts: [
          { level: "critical", metric: "a", message: "Cypher is down" },
          { level: "warning", metric: "b", message: "Latency high" },
        ],
      }),
    );
    renderPage();
    const crit = (await screen.findByText("Cypher is down")).closest(
      "div",
    ) as HTMLElement;
    expect(crit).toHaveClass("bg-rose-50");
    expect(screen.getByText("Latency high").closest("div")).toHaveClass(
      "bg-amber-50",
    );
  });

  it("switches time ranges", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Company");
    const before = m.snapshot.mock.calls.length;
    const buttons = screen.getAllByRole("button");
    await user.click(buttons[0]);
    await user.click(buttons[buttons.length - 1]);
    await waitFor(() =>
      expect(m.snapshot.mock.calls.length).toBeGreaterThan(before),
    );
  });

  it("handles loading, error, empty and forbidden states", async () => {
    m.snapshot.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(
      screen.getByText("Loading graph observability…"),
    ).toBeInTheDocument();
    first.unmount();

    m.snapshot.mockRejectedValueOnce(new Error("graph down"));
    const second = renderPage();
    await screen.findByText("graph down");
    second.unmount();

    m.snapshot.mockResolvedValueOnce(null);
    const third = renderPage();
    await waitFor(() => expect(m.snapshot).toHaveBeenCalledTimes(3));
    await waitFor(() =>
      expect(screen.queryByText("Loading graph observability…")).toBeNull(),
    );
    expect(third.container).toBeEmptyDOMElement();
    third.unmount();

    m.session = { role: "member" };
    m.snapshot.mockClear();
    renderPage();
    expect(m.snapshot).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Graph observability")).toBeNull();
  });

  it("does not fetch without a session", () => {
    m.session = null;
    renderPage();
    expect(m.snapshot).not.toHaveBeenCalled();
  });
});
