"use client";

import { lazy, Suspense, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import type { ChartRow, ChartSeries } from "@/components/ui/charts/types";

// Recharts loads only when a chart is on screen (performance budget).
const LazyPlot = lazy(() => import("@/components/ui/charts/ChartPlot"));

export type ChartFrameProps = {
  title: string;
  /** The finding in one sentence; also the text alternative of the plot. */
  summary: string;
  /** "line" for change over time, "bar" for comparing amounts. */
  kind: "line" | "bar";
  /** Heading of the category column in the table view, for example "Date". */
  categoryLabel: string;
  /** At most five series; the order fixes each colour. */
  series: readonly ChartSeries[];
  rows: readonly ChartRow[];
  formatValue?: (value: number) => string;
  isLoading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  /** What would create the data. */
  emptyHint?: string;
  /** Period switch or a link to the full page. */
  actions?: ReactNode;
};

const PLOT_HEIGHT = "h-[240px]";

/** One chart with its title, states, legend and an equivalent table. */
export function ChartFrame({
  title,
  summary,
  kind,
  categoryLabel,
  series,
  rows,
  formatValue = String,
  isLoading = false,
  error,
  onRetry,
  emptyHint,
  actions,
}: ChartFrameProps) {
  const t = useTranslations("ui");
  const [asTable, setAsTable] = useState(false);
  const ready = !isLoading && !error && rows.length > 0;
  const plotSkeleton = (
    <div
      aria-hidden="true"
      className={`bg-app-subtle animate-pulse rounded-lg ${PLOT_HEIGHT}`}
    />
  );

  return (
    <section
      aria-label={title}
      className="border-app-border bg-app-surface min-w-0 rounded-lg border p-4"
    >
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-app-ink text-base font-semibold">{title}</h3>
          {ready ? (
            <p className="text-app-ink-muted mt-0.5 text-sm">{summary}</p>
          ) : null}
        </div>
        <div className="flex items-center gap-1">
          {actions}
          {ready ? (
            <Button
              variant="ghost"
              size="sm"
              aria-pressed={asTable}
              onClick={() => setAsTable((previous) => !previous)}
            >
              {asTable ? t("chart.showChart") : t("chart.showTable")}
            </Button>
          ) : null}
        </div>
      </div>
      <SectionState
        isLoading={isLoading}
        error={error}
        onRetry={onRetry}
        isEmpty={rows.length === 0}
        emptyTitle={t("noDataYet")}
        emptyDescription={emptyHint}
        skeleton={plotSkeleton}
      >
        {asTable ? (
          <div className={`overflow-auto ${PLOT_HEIGHT}`}>
            <table className="w-full text-sm tabular-nums">
              <caption className="sr-only">{title}</caption>
              <thead className="text-app-ink-muted text-start">
                <tr className="border-app-border border-b">
                  <th scope="col" className="py-2 text-start font-medium">
                    {categoryLabel}
                  </th>
                  {series.map((item) => (
                    <th
                      key={item.key}
                      scope="col"
                      className="py-2 text-end font-medium"
                    >
                      {item.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr
                    key={row.category}
                    className="border-app-border border-b last:border-b-0"
                  >
                    <th scope="row" className="py-2 text-start font-normal">
                      {row.category}
                    </th>
                    {series.map((item) => {
                      const value = row.values[item.key];
                      return (
                        <td key={item.key} className="py-2 text-end">
                          {value == null ? "-" : formatValue(value)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <>
            {/* The summary and the table carry the content for assistive tech. */}
            <div aria-hidden="true" dir="ltr" className={PLOT_HEIGHT}>
              <Suspense fallback={plotSkeleton}>
                <LazyPlot
                  kind={kind}
                  series={series}
                  rows={rows}
                  formatValue={formatValue}
                />
              </Suspense>
            </div>
            {series.length > 1 ? (
              <ul className="text-app-ink-muted mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm">
                {series.map((item, index) => (
                  <li key={item.key} className="flex items-center gap-1.5">
                    <span
                      aria-hidden="true"
                      className="h-2.5 w-2.5 rounded-sm"
                      style={{ background: `var(--app-chart-${index + 1})` }}
                    />
                    {item.label}
                  </li>
                ))}
              </ul>
            ) : null}
          </>
        )}
      </SectionState>
    </section>
  );
}
