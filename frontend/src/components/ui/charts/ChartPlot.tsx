"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { ChartRow, ChartSeries } from "@/components/ui/charts/types";

type ChartPlotProps = {
  kind: "line" | "bar";
  series: readonly ChartSeries[];
  rows: readonly ChartRow[];
  formatValue: (value: number) => string;
};

const AXIS = {
  tick: { fill: "var(--app-ink-subtle)", fontSize: 12 },
  axisLine: false,
  tickLine: false,
} as const;

const TOOLTIP_STYLE = {
  border: "1px solid var(--app-border)",
  borderRadius: 8,
  background: "var(--app-surface)",
  color: "var(--app-ink)",
  fontSize: 13,
} as const;

/** Tooltip and axis text of one value; Recharts types it loosely. */
export function formatPlotValue(
  value: unknown,
  formatValue: (value: number) => string,
): string {
  return typeof value === "number" ? formatValue(value) : "-";
}

/** The Recharts part of ChartFrame, in its own chunk. Do not import it directly. */
export default function ChartPlot({
  kind,
  series,
  rows,
  formatValue,
}: ChartPlotProps) {
  const data = rows.map((row) => ({ category: row.category, ...row.values }));
  const format = (value: unknown) => formatPlotValue(value, formatValue);
  const shared = (
    <>
      <CartesianGrid vertical={false} stroke="var(--app-chart-grid)" />
      <XAxis dataKey="category" minTickGap={24} {...AXIS} />
      <YAxis width={48} tickFormatter={format} {...AXIS} />
      <Tooltip
        contentStyle={TOOLTIP_STYLE}
        cursor={
          kind === "bar"
            ? { fill: "var(--app-subtle)" }
            : { stroke: "var(--app-border-control)" }
        }
        formatter={format}
      />
    </>
  );
  const margin = { top: 8, right: 8, left: 0, bottom: 0 };
  return (
    <ResponsiveContainer width="100%" height="100%">
      {kind === "line" ? (
        <LineChart data={data} margin={margin}>
          {shared}
          {series.map((item, index) => (
            <Line
              key={item.key}
              dataKey={item.key}
              name={item.label}
              type="linear"
              stroke={`var(--app-chart-${index + 1})`}
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              dot={false}
              activeDot={{ r: 4, stroke: "var(--app-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      ) : (
        <BarChart data={data} margin={margin} barGap={2}>
          {shared}
          {series.map((item, index) => (
            <Bar
              key={item.key}
              dataKey={item.key}
              name={item.label}
              fill={`var(--app-chart-${index + 1})`}
              maxBarSize={24}
              radius={[4, 4, 0, 0]}
              isAnimationActive={false}
            />
          ))}
        </BarChart>
      )}
    </ResponsiveContainer>
  );
}
