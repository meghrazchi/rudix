import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { AgentInsightsPage } from "@/components/protect/AgentInsightsPage";
import { protectErrorKey } from "@/components/protect/errors";
import { Field, FormActions, Overlay } from "@/components/protect/ui";
import {
  answer,
  apiError,
  findDialog,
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

setUpProtectBackend();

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
    expect(screen.queryByRole("note")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Last days: 7" }));
    await waitFor(() =>
      expect(sent("GET /ai-security/insights/trends").at(-1)?.query).toEqual({
        days: 7,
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
    expect(await screen.findByRole("note")).toHaveTextContent(
      "monitoring is off",
    );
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

  it("cannot be saved twice at once", () => {
    renderProtect(<FormActions pending error={null} onCancel={vi.fn()} />);
    expect(screen.getByRole("button", { name: /Loading/ })).toBeDisabled();
  });

  it("does not show a validation text it does not know", () => {
    renderProtect(
      <Field label="Name" hint="Hint" error="Raw library text">
        {(control) => <input {...control} />}
      </Field>,
    );
    expect(screen.getByLabelText("Name")).toHaveAccessibleDescription(
      "Hint Not valid",
    );
  });

  it("keeps the focus in a dialog when the page renders again", async () => {
    const closed: string[] = [];
    const view = (name: string) => (
      <Overlay title="Title" onClose={() => closed.push(name)}>
        <input aria-label="Text" />
      </Overlay>
    );
    const user = userEvent.setup();
    const { rerender } = renderProtect(view("first"));
    await findDialog();
    await user.type(screen.getByLabelText("Text"), "ab");
    rerender(view("second"));
    await new Promise((done) => requestAnimationFrame(done));
    expect(screen.getByLabelText("Text")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(closed).toEqual(["second"]);
  });
});
