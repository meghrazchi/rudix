import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useReportFilters } from "@/components/reports/ReportFilters";
import {
  AccessPostureChart,
  FeatureAdoptionChart,
} from "@/components/reports/ReportOperationalCharts";
import { OverviewBarChart } from "@/components/reports/ReportsOverviewCharts";

// jsdom gives charts no size, so the tooltip never opens. This stand-in calls the
// tooltip formatter with a fixed value and prints the result.
vi.mock("recharts", () => {
  const Box = ({ children }: { children?: React.ReactNode }) => (
    <div>{children}</div>
  );
  const Nothing = () => null;
  return {
    ResponsiveContainer: Box,
    BarChart: Box,
    LineChart: Box,
    PieChart: Box,
    Bar: Box,
    Pie: Box,
    Line: Nothing,
    Cell: ({ fill }: { fill?: string }) => (
      <span data-testid="cell" data-fill={fill} />
    ),
    CartesianGrid: Nothing,
    XAxis: Nothing,
    YAxis: Nothing,
    Legend: Nothing,
    LabelList: Nothing,
    Tooltip: ({ formatter }: { formatter?: (value: number) => unknown }) => (
      <output data-testid="tooltip">{JSON.stringify(formatter?.(1500))}</output>
    ),
  };
});

describe("report chart formatting", () => {
  it("formats overview values compactly and colours bars by tone", () => {
    render(
      <OverviewBarChart
        locale="en"
        items={[
          { label: "High", value: 3, tone: "healthy" },
          { label: "Other", value: 1 },
        ]}
      />,
    );

    expect(screen.getByTestId("tooltip")).toHaveTextContent('"1.5K"');
    expect(
      screen.getAllByTestId("cell").map((cell) => cell.dataset.fill),
    ).toEqual(["#10b981", "#6254d9"]);
  });

  it("shows adoption values as labelled percentages", () => {
    render(
      <FeatureAdoptionChart
        data={[{ feature: "Chat", adoption: 64 }]}
        adoptionLabel="Adoption"
      />,
    );

    expect(screen.getByTestId("tooltip")).toHaveTextContent(
      '["1500%","Adoption"]',
    );
  });

  it("labels access posture values with the resource label", () => {
    render(
      <AccessPostureChart
        data={[{ name: "Critical", value: 2, color: "#f43f5e" }]}
        resourcesLabel="Resources"
      />,
    );

    expect(screen.getByTestId("tooltip")).toHaveTextContent(
      '["1500%","Resources"]',
    );
  });
});

describe("useReportFilters", () => {
  it("rejects use outside the provider", () => {
    function Orphan() {
      useReportFilters();
      return null;
    }
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Orphan />)).toThrow(
      "useReportFilters must be used inside ReportFiltersProvider",
    );
    error.mockRestore();
  });
});
