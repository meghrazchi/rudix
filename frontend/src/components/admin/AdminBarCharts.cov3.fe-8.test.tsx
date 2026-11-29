import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { HorizontalBarChart } from "@/components/admin/AdminBarCharts";

// jsdom has no layout, so recharts never shows a tooltip; this stand-in calls
// the formatter the chart passes to it.
vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: ReactNode }) => <>{children}</>;
  const Empty = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: Pass,
    Bar: Empty,
    CartesianGrid: Empty,
    XAxis: Empty,
    YAxis: Empty,
    Tooltip: ({ formatter }: { formatter: (value: unknown) => ReactNode }) => (
      <output>{formatter("12")}</output>
    ),
  };
});

const data = [{ label: "Search", value: 12 }];

describe("HorizontalBarChart tooltip", () => {
  it("formats the numeric value when a formatter is given", () => {
    const formatValue = vi.fn((value: number) => `${value} calls`);
    render(
      <HorizontalBarChart
        data={data}
        labelWidth={80}
        formatValue={formatValue}
      />,
    );
    expect(screen.getByText("12 calls")).toBeInTheDocument();
    expect(formatValue).toHaveBeenCalledWith(12);
  });

  it("passes the value through without a formatter", () => {
    render(<HorizontalBarChart data={data} labelWidth={80} />);
    expect(screen.getByRole("status")).toHaveTextContent("12");
  });
});
