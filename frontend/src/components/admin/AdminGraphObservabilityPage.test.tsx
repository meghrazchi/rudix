import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminGraphObservabilityPage } from "@/components/admin/AdminGraphObservabilityPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const PATH = "/admin/graph/observability";
const snapshot = (over: Record<string, unknown> = {}) => ({
  graph_enabled: true,
  neo4j_reachable: true,
  extraction: {
    total_runs: 100,
    succeeded: 90,
    failed: 7,
    running: 1,
    skipped: 2,
    success_rate: 0.93,
    telemetry_missing: false,
  },
  entities: {
    total_entities: 1840,
    by_type: [
      { entity_type: "Project", count: 20, avg_confidence: 0.8 },
      { entity_type: "Person", count: 50, avg_confidence: 0.8 },
    ],
    avg_confidence: 0.82,
    low_confidence_count: 61,
    telemetry_missing: false,
  },
  relations: {
    total_relations: 4120,
    avg_confidence: 0.77,
    low_confidence_count: 21,
    telemetry_missing: false,
  },
  queries: {
    graphrag_queries: 640,
    graphrag_failures: 9,
    failure_rate: 0.01,
    avg_expansion_size: 12.4,
    avg_latency_ms: 1240,
    p95_latency_ms: 3900,
    fallback_to_rag: 140,
    fallback_rate: 0.22,
    cypher_failures: 2,
    cypher_failure_rate: 0.03,
    telemetry_missing: false,
  },
  thresholds: {
    extraction_failure_rate_max: 0.2,
    query_failure_rate_max: 0.1,
    graphrag_fallback_rate_max: 0.25,
    low_confidence_entity_rate_max: 0.3,
    query_latency_ms_max: 5000,
  },
  alerts: [],
  trends: [
    {
      day: "2026-12-23",
      extraction_failure_rate: null,
      graphrag_failure_rate: null,
      fallback_rate: null,
    },
    {
      day: "2026-12-24",
      extraction_failure_rate: null,
      graphrag_failure_rate: null,
      fallback_rate: 0.2,
    },
  ],
  ...over,
});
const render = (role: AppRole = "admin") =>
  renderWithProviders(<AdminGraphObservabilityPage />, {
    session: testSession(role),
  });

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({ [PATH]: snapshot() });
});

describe("graph health", () => {
  it("shows size, failures, figures and limits", async () => {
    render();
    expect(
      await screen.findByText("Everything works. No value is over its limit."),
    ).toBeInTheDocument();
    for (const value of ["1,840", "4,120", "93%", "99%", "3.9 sec", "12"]) {
      expect(screen.getByText(value)).toBeInTheDocument();
    }
    expect(
      screen.getByText("Failed in this period: 7 documents, 9 questions."),
    ).toBeInTheDocument();
    expect(screen.getByText("Most entries: Person.")).toBeInTheDocument();
    const chart = within(
      screen.getByRole("region", { name: "Failures over time" }),
    );
    fireEvent.click(chart.getByRole("button", { name: "Show as table" }));
    expect(chart.getAllByRole("row")).toHaveLength(2);
    expect(
      screen.getByRole("row", { name: /Time of the slowest 5%/, hidden: true }),
    ).toHaveTextContent("5 secGRAPH_ALERT_QUERY_LATENCY_MS_MAX");
    expect(screen.getByRole("link", { name: "Features" })).toHaveAttribute(
      "href",
      "/admin/organization/features",
    );
    expect(api.current.callsTo(PATH)[0].query).toEqual({
      from: "2026-11-26",
      to: "2026-12-25",
    });
  });

  it("names problems in words, and unknown ones as reported", async () => {
    api.current.reply({
      [PATH]: snapshot({
        alerts: [
          { level: "critical", metric: "neo4j_reachable", message: "a" },
          { level: "warning", metric: "new_metric", message: "Something new" },
        ],
      }),
    });
    render();
    const problems = await screen.findByRole("list", { name: "Problems" });
    expect(
      within(problems)
        .getAllByRole("listitem")
        .map((entry) => entry.textContent),
    ).toEqual([
      "The graph database cannot be reached. Answers come without the graph.",
      "Something new",
    ]);
  });

  it("invents nothing without measurements", async () => {
    const { extraction, entities, relations, queries } = snapshot();
    api.current.reply({
      [PATH]: snapshot({
        extraction: { ...extraction, success_rate: null },
        entities: {
          ...entities,
          by_type: [],
          avg_confidence: null,
          telemetry_missing: true,
        },
        relations: { ...relations, telemetry_missing: true },
        queries: {
          ...queries,
          failure_rate: null,
          avg_latency_ms: null,
          avg_expansion_size: null,
        },
        trends: [],
      }),
    });
    render();
    await waitFor(() =>
      expect(screen.getAllByText("No data yet")).toHaveLength(6),
    );
  });

  it("explains a graph that is turned off, a failure and a refusal", async () => {
    api.current.reply({ [PATH]: snapshot({ graph_enabled: false }) });
    const off = render();
    expect(
      await screen.findByText("The knowledge graph is turned off"),
    ).toBeInTheDocument();
    off.unmount();
    api.current.reply({ [PATH]: apiFailure(500) });
    const failed = render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [PATH]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
    failed.unmount();
    api.current.reset();
    render("member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
