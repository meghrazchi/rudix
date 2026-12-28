import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentInsightsPage } from "@/components/protect/AgentInsightsPage";
import { protectErrorKey } from "@/components/protect/errors";
import { useFieldError } from "@/components/protect/parts";
import { setAddress } from "@/test/live-navigation";
import {
  answer,
  apiError,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
// jsdom has no layout, so recharts draws nothing. The stand-ins show what the
// chart passes on.
vi.mock("recharts", () => {
  const Empty = () => null;
  return {
    ResponsiveContainer: ({ children }: { children: ReactNode }) => children,
    BarChart: ({ data, children }: { data: object[]; children: ReactNode }) => (
      <div data-testid="chart" data-rows={JSON.stringify(data)}>
        {children}
      </div>
    ),
    Bar: ({ name }: { name: string }) => <i data-testid="bar">{name}</i>,
    CartesianGrid: Empty,
    YAxis: Empty,
    XAxis: ({ tickFormatter }: { tickFormatter: (day: string) => string }) => (
      <i data-testid="tick">{tickFormatter("2026-12-01")}</i>
    ),
    Tooltip: ({
      formatter,
      labelFormatter,
    }: {
      formatter: (value: number, name: string) => ReactNode;
      labelFormatter: (day: string) => ReactNode;
    }) => (
      <i data-testid="tooltip">
        {labelFormatter("2026-12-02")}|{formatter(5, "Broad sharing")}|
        {formatter(1, "Not monitored")}
      </i>
    ),
  };
});

vi.mock("next/navigation", () => import("@/test/live-navigation"));

setUpProtectBackend();
beforeEach(() => setAddress("/protect"));

const period = {
  first_day: "2026-12-01",
  last_day: "2026-12-02",
  days_without_data: 1,
};
function backend({ empty = false, monitoring = true } = {}) {
  answer("GET /ai-security/settings", {
    monitoring_enabled: monitoring,
    event_retention_days: 90,
    issue_retention_days: 365,
    event_retention_is_default: true,
    issue_retention_is_default: true,
    show_monitoring_notice: true,
  });
  answer("GET /ai-security/insights/trends", {
    ...period,
    total: 3,
    by_threat_type: { broad_sharing: 3 },
    days: [
      {
        day: "2026-12-01",
        state: "data",
        issues: 3,
        by_threat_type: { broad_sharing: 3 },
      },
      ...(empty
        ? []
        : [
            {
              day: "2026-12-02",
              state: "no_data",
              issues: null,
              by_threat_type: null,
            },
          ]),
    ],
  });
  answer("GET /ai-security/insights/agents", {
    ...period,
    total: 3,
    sources: empty
      ? []
      : [
          {
            source: "agent",
            issues: 3,
            policies: [
              { policy_id: "p1", name: "Mix", detector: null, issues: 2 },
              { policy_id: null, name: null, detector: null, issues: 1 },
            ],
          },
        ],
  });
  answer("GET /ai-security/insights/topics", {
    ...period,
    total: 4,
    days: [
      { day: "2026-12-01", state: "data", high: 3, medium: 1 },
      { day: "2026-12-02", state: "no_data", high: null, medium: null },
    ],
    topics: empty
      ? []
      : [
          { topic_id: "t1", name: "Mergers", high: 3, medium: 0 },
          { topic_id: "t2", name: null, high: 0, medium: 1 },
        ],
  });
}

describe("AgentInsightsPage", () => {
  it("shows charts, tables, and days without monitoring as gaps", async () => {
    backend();
    renderProtect(<AgentInsightsPage />);
    const issues = (
      await screen.findByRole("heading", { name: "Issues per day" })
    ).closest("section") as HTMLElement;
    const chart = await within(issues).findByTestId("chart");
    expect(JSON.parse(chart.dataset.rows as string)).toEqual([
      { day: "2026-12-01", broad_sharing: 3 },
      { day: "2026-12-02", gap: 1 },
    ]);
    // The grey column of a gap has no number in the tooltip.
    expect(within(issues).getByTestId("tooltip").textContent).toMatch(
      /^2026-12-02.*\|5\|$/,
    );
    expect(within(issues).getAllByTestId("bar")).toHaveLength(7);
    expect(
      within(issues).getByText(/Days without monitoring: 1/),
    ).toBeInTheDocument();
    const rows = within(issues).getAllByRole("row", { hidden: true });
    expect(rows).toHaveLength(3);
    expect(rows[2]).toHaveTextContent("Not monitored");

    expect(await screen.findByText("Mix")).toBeInTheDocument();
    expect(screen.getByText("Deleted policy")).toBeInTheDocument();
    expect(await screen.findByText("Mergers")).toBeInTheDocument();
    expect(screen.getByText("Deleted topic")).toBeInTheDocument();
    expect(screen.queryByText(/monitoring is off/)).not.toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Period"), "90d");
    await waitFor(() =>
      expect(sent("GET /ai-security/insights/trends").at(-1)?.query).toEqual({
        days: 90,
      }),
    );
  });

  it("is clear about an empty period and monitoring that is off", async () => {
    backend({ empty: true, monitoring: false });
    renderProtect(<AgentInsightsPage />);
    expect(
      await screen.findByText("No issues in this period"),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("link", { name: "Define topics" }),
    ).toHaveAttribute("href", "/protect/detectors");
    expect(await screen.findByText(/monitoring is off/)).toBeInTheDocument();
    expect(
      screen.queryByText(/Days without monitoring/),
    ).not.toBeInTheDocument();
  });
});

describe("shared pieces", () => {
  it("maps errors to words of ours", () => {
    expect(protectErrorKey(new Error("raw"))).toBe("generic");
    expect(protectErrorKey(apiError(500))).toBe("generic");
    expect(protectErrorKey(apiError(404))).toBe("notFound");
    expect(protectErrorKey(apiError(409, "note_limit"))).toBe("limit");
  });

  it("does not show a validation text it does not know", () => {
    function Shown({ error }: { error?: string }) {
      return <p>{useFieldError()(error) ?? "No error"}</p>;
    }
    const { rerender } = renderProtect(<Shown error="Raw library text" />);
    expect(screen.getByText("Not valid")).toBeInTheDocument();
    rerender(<Shown error="required" />);
    expect(screen.getByText("Required")).toBeInTheDocument();
    rerender(<Shown />);
    expect(screen.getByText("No error")).toBeInTheDocument();
  });
});
