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

import type { DaySeries, DayValues } from "@/components/protect/day-series";

/** Stacked bars per day; a day nobody watched is a grey column, not a zero. */
export default function DayChart({
  days,
  series,
  formatDay,
  noDataLabel,
}: {
  days: DayValues[];
  series: DaySeries[];
  formatDay: (day: string) => string;
  noDataLabel: string;
}) {
  return (
    <div className="h-60 w-full" dir="ltr">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={days.map((item) => ({
            ...item.values,
            day: item.day,
            gap: item.values ? undefined : 1,
          }))}
          margin={{ left: 0, right: 8, top: 8 }}
          accessibilityLayer={false}
        >
          <CartesianGrid vertical={false} stroke="var(--app-chart-grid)" />
          <XAxis
            dataKey="day"
            tickFormatter={formatDay}
            tickLine={false}
            axisLine={{ stroke: "var(--app-border)" }}
            tick={{ fill: "var(--app-ink-muted)", fontSize: 11 }}
            minTickGap={24}
          />
          <YAxis
            allowDecimals={false}
            width={36}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "var(--app-ink-muted)", fontSize: 11 }}
          />
          {/* Only gives the grey columns their full height. */}
          <YAxis yAxisId="gap" hide domain={[0, 1]} />
          <Tooltip
            cursor={{ fill: "var(--app-subtle)" }}
            contentStyle={{ borderRadius: 8, borderColor: "var(--app-border)" }}
            labelFormatter={(day) => formatDay(String(day))}
            formatter={(value, name) => (name === noDataLabel ? "" : value)}
          />
          <Bar
            yAxisId="gap"
            dataKey="gap"
            name={noDataLabel}
            fill="var(--app-muted)"
            maxBarSize={24}
          />
          {series.map((item) => (
            <Bar
              key={item.key}
              dataKey={item.key}
              name={item.label}
              stackId="day"
              fill={item.color}
              stroke="var(--app-surface)"
              strokeWidth={1}
              maxBarSize={24}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
