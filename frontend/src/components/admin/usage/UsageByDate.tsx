"use client";

import { useTranslations } from "next-intl";

import { useFigures } from "@/components/admin/insights/use-figures";
import type { UsageData } from "@/components/admin/usage/use-usage-data";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import type { UsageDashboardPoint } from "@/lib/api/admin-usage";

/** Every day (or week) with activity, newest first. */
export function UsageByDate({ data }: { data: UsageData }) {
  const t = useTranslations("adminUsage");
  const figures = useFigures();
  const { usage } = data;
  const count = (
    id: string,
    header: string,
    pick: (row: UsageDashboardPoint) => number,
    format: (value: number) => string = figures.number,
  ): TableColumn<UsageDashboardPoint> => ({
    id,
    header,
    align: "end",
    cell: (row) => format(pick(row)),
    sortValue: pick,
  });
  const columns: TableColumn<UsageDashboardPoint>[] = [
    {
      id: "period",
      header: t("period"),
      cell: (row) =>
        row.period_start === row.period_end
          ? figures.day(row.period_start)
          : `${figures.day(row.period_start)} - ${figures.day(row.period_end)}`,
      sortValue: (row) => row.period_start,
    },
    count("cost", t("cost"), (row) => row.estimated_cost_usd, figures.money),
    count("people", t("activeUsers"), (row) => row.active_users),
    count("events", t("chatEvents"), (row) => row.questions_asked),
    count("input", t("tokensIn"), (row) => row.input_tokens),
    count("output", t("tokensOut"), (row) => row.output_tokens),
    {
      ...count("agents", t("agentRuns"), (row) => row.agent_runs),
      defaultHidden: true,
    },
    {
      ...count("evaluations", t("evalRuns"), (row) => row.evaluation_runs),
      defaultHidden: true,
    },
    {
      id: "latency",
      header: t("latency"),
      align: "end",
      defaultHidden: true,
      cell: (row) =>
        row.avg_latency_ms == null ? "-" : figures.seconds(row.avg_latency_ms),
      sortValue: (row) => row.avg_latency_ms ?? null,
    },
  ];
  return (
    <DataTable
      label={t("trends")}
      storageKey="usage-by-date"
      columns={columns}
      rows={[...(usage.data?.series ?? [])].reverse()}
      rowId={(row) => row.period_start}
      isLoading={usage.isPending}
      error={usage.error}
      onRetry={() => void usage.refetch()}
      emptyTitle={t("noEvents")}
    />
  );
}
