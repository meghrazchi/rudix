"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ReportLink } from "@/components/reports/ReportLink";
import { useConflicts } from "@/components/reports/report-queries";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";

const SEVERITIES = ["security_risk", "blocking", "warning", "info"] as const;

/** Access rules that contradict each other, the dangerous ones first. */
export function AccessReport() {
  const t = useTranslations("reports.access");
  const figures = useFigures();
  const { data, loading, error, onRetry } = useConflicts();
  const items = [...(data?.items ?? [])].sort(
    (left, right) =>
      SEVERITIES.indexOf(left.severity) - SEVERITIES.indexOf(right.severity),
  );
  return (
    <SectionState
      isLoading={loading}
      error={error}
      onRetry={onRetry}
      isEmpty={items.length === 0}
      emptyTitle={t("empty")}
      emptyDescription={t("emptyHint")}
      emptyAction={
        <ReportLink href="/admin/people/access?tab=report">
          {t("report")}
        </ReportLink>
      }
    >
      <div className="space-y-6">
        <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
          {SEVERITIES.map((severity) => (
            <StatTile
              key={severity}
              label={t(`severities.${severity}`)}
              value={figures.number(
                items.filter((item) => item.severity === severity).length,
              )}
            />
          ))}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <p className="text-app-ink-muted text-sm">
            {t("shown", { shown: items.length, total: data?.total ?? 0 })}
          </p>
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <ReportLink href="/admin/people/roles?tab=access">
              {t("solve")}
            </ReportLink>
            <ReportLink href="/admin/people/access?tab=report">
              {t("report")}
            </ReportLink>
          </div>
        </div>
        <FigureTable
          label={t("title")}
          columns={[
            {
              id: "conflict",
              header: t("conflict"),
              cell: (row) =>
                row.conflict_summary ?? row.conflict_type.replaceAll("_", " "),
            },
            {
              id: "severity",
              header: t("severity"),
              cell: (row) => t(`severities.${row.severity}`),
            },
            {
              id: "resource",
              header: t("resource"),
              wideOnly: true,
              cell: (row) => row.resource_type.replaceAll("_", " "),
            },
            {
              id: "found",
              header: t("found"),
              align: "end",
              wideOnly: true,
              cell: (row) => <RelativeDate value={row.detected_at} />,
            },
          ]}
          rows={items}
          rowId={(row) => row.id}
        />
      </div>
    </SectionState>
  );
}
