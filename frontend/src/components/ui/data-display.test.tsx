import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

// jsdom has no layout; a fixed size lets Recharts draw.
vi.mock("recharts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("recharts")>();
  const { cloneElement } = await import("react");
  return {
    ...actual,
    ResponsiveContainer: ({
      children,
    }: {
      children: ReactElement<{ width: number; height: number }>;
    }) => cloneElement(children, { width: 400, height: 240 }),
  };
});

import { ChartFrame, SectionState, StatTile } from "@/components/ui";
import { formatPlotValue } from "@/components/ui/charts/ChartPlot";
import { sparklinePoints } from "@/components/ui/StatTile";
import { normalizeApiError } from "@/lib/api/errors";

const SERIES = [
  { key: "asked", label: "Questions" },
  { key: "people", label: "People" },
];
const ROWS = [
  { category: "1 May", values: { asked: 4, people: 2 } },
  { category: "2 May", values: { asked: 9, people: null } },
];

describe("StatTile", () => {
  it("shows value, change in words, trend and link", () => {
    const { container } = render(
      <StatTile
        label="Questions"
        value="1,204"
        change={{ label: "+12%", direction: "up", good: true }}
        trend={[1, 3, 2]}
        href="/admin/insights/usage"
      />,
    );
    expect(screen.getByRole("link")).toHaveTextContent("1,204");
    expect(screen.getByText("+12%")).toHaveClass("text-app-success");
    expect(screen.getByText("vs. before")).toHaveAttribute(
      "title",
      "compared with the period before",
    );
    expect(container.querySelector("polyline")).not.toBeNull();
  });

  it("colours a change only by its meaning", () => {
    const { rerender } = render(
      <StatTile
        label="Cost"
        value="$3"
        trend={[1]}
        change={{ label: "+9%", direction: "up", good: false }}
      />,
    );
    expect(screen.getByText("+9%")).toHaveClass("text-app-danger");
    rerender(
      <StatTile
        label="Cost"
        value="$3"
        change={{ label: "0%", direction: "flat" }}
      />,
    );
    expect(screen.getByText("0%")).toHaveClass("text-app-ink-subtle");
  });

  it("says what the number is part of", () => {
    render(<StatTile label="Scanned" value="18" note="of 20 documents" />);
    expect(screen.getByText("of 20 documents")).toBeInTheDocument();
  });

  it("never invents a number", () => {
    const { rerender } = render(
      <StatTile label="Cost" value={null} emptyHint="Ask a question" />,
    );
    expect(screen.getByText("No data yet")).toBeInTheDocument();
    expect(screen.getByText("Ask a question")).toBeInTheDocument();
    rerender(<StatTile label="Cost" value={null} />);
    expect(screen.queryByText("Ask a question")).toBeNull();
    rerender(<StatTile label="Cost" value={null} loading />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
  });

  it("puts a flat trend in the middle", () => {
    expect(sparklinePoints([5, 5])).toBe("0.0,12.0 72.0,12.0");
    expect(sparklinePoints([0, 10])).toBe("0.0,22.0 72.0,2.0");
  });
});

describe("ChartFrame", () => {
  const props = {
    title: "Activity",
    summary: "Questions doubled.",
    categoryLabel: "Date",
    series: SERIES,
    rows: ROWS,
  };

  it("draws lines with a legend and offers the same data as a table", async () => {
    const { container } = render(
      <ChartFrame {...props} kind="line" formatValue={(n) => `${n} x`} />,
    );
    expect(await screen.findByText("1 May")).toBeInTheDocument();
    expect(container.querySelectorAll(".recharts-line")).toHaveLength(2);
    expect(screen.getByText("Questions doubled.")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);

    await userEvent.click(
      screen.getByRole("button", { name: "Show as table" }),
    );
    const table = screen.getByRole("table", { name: "Activity" });
    expect(within(table).getByText("9 x")).toBeInTheDocument();
    expect(within(table).getByText("-")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show chart" }));
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("draws bars without a legend for one series", async () => {
    const { container } = render(
      <ChartFrame {...props} kind="bar" series={SERIES.slice(0, 1)} />,
    );
    await screen.findByText("1 May");
    expect(container.querySelectorAll(".recharts-bar")).toHaveLength(1);
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("shows loading, empty and error states of its own", async () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <ChartFrame {...props} kind="line" rows={[]} isLoading />,
    );
    expect(screen.queryByText("Questions doubled.")).toBeNull();
    rerender(
      <ChartFrame {...props} kind="line" rows={[]} emptyHint="Ask first" />,
    );
    expect(screen.getByText("No data yet")).toBeInTheDocument();
    expect(screen.getByText("Ask first")).toBeInTheDocument();
    rerender(
      <ChartFrame
        {...props}
        kind="line"
        error={new Error("x")}
        onRetry={onRetry}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("formats only numbers", () => {
    expect(formatPlotValue(3, (n) => `${n}%`)).toBe("3%");
    expect(formatPlotValue(undefined, String)).toBe("-");
  });
});

describe("SectionState", () => {
  it("chooses skeleton, forbidden, error, empty or content", () => {
    const { rerender } = render(<SectionState isLoading>content</SectionState>);
    expect(screen.queryByText("content")).toBeNull();
    rerender(
      <SectionState isLoading skeleton={<p>own skeleton</p>}>
        content
      </SectionState>,
    );
    expect(screen.getByText("own skeleton")).toBeInTheDocument();
    rerender(
      <SectionState
        isLoading={false}
        error={normalizeApiError({
          status: 403,
          payload: null,
          requestId: "req-1",
        })}
      >
        content
      </SectionState>,
    );
    expect(
      screen.getByRole("heading", { level: 2, name: "You do not have access" }),
    ).toBeInTheDocument();
    rerender(
      <SectionState isLoading={false} isEmpty emptyTitle="Nothing yet">
        content
      </SectionState>,
    );
    expect(screen.getByText("Nothing yet")).toBeInTheDocument();
    rerender(<SectionState isLoading={false}>content</SectionState>);
    expect(screen.getByText("content")).toBeInTheDocument();
  });
});
