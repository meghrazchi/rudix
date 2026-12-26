"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export type BarChartDatum = { label: string; value: number };

/** Horizontal bar chart shared by the admin report pages (recharts, R07-03). */
export function HorizontalBarChart({
  data,
  labelWidth,
  formatValue,
}: {
  data: BarChartDatum[];
  labelWidth: number;
  formatValue?: (value: number) => string;
}) {
  return (
    <div className="h-52 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ left: 4, right: 16 }}>
          <CartesianGrid horizontal={false} stroke="var(--app-chart-grid)" />
          <XAxis type="number" hide domain={[0, "dataMax"]} />
          <YAxis
            type="category"
            dataKey="label"
            width={labelWidth}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "var(--app-ink-muted)", fontSize: 11 }}
          />
          <Tooltip
            contentStyle={{ borderRadius: 8, borderColor: "var(--app-border)" }}
            formatter={(value) =>
              formatValue ? formatValue(Number(value)) : value
            }
          />
          <Bar
            dataKey="value"
            radius={[0, 6, 6, 0]}
            barSize={12}
            fill="var(--app-chart-1)"
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
