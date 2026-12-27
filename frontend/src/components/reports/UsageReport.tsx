"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import { usePeriodLink } from "@/components/admin/insights/PeriodSelect";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { usePeople } from "@/components/admin/insights/use-people";
import { QuestionsChart } from "@/components/reports/QuestionsChart";
import { ReportLink } from "@/components/reports/ReportLink";
import { useQuestions, useUsage } from "@/components/reports/report-queries";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";

/** Who asks, how often, and what else is used. */
export function UsageReport() {
  const t = useTranslations("reports.usage");
  const usageText = useTranslations("adminUsage");
  const figures = useFigures();
  const link = usePeriodLink();
  const { nameOf } = usePeople();
  const { data: usage, ...state } = useUsage();
  const { data: questions, ...questionState } = useQuestions();
  const asked = questions?.points.reduce(
    (sum, point) => sum + point.total_queries,
    0,
  );
  const people = usage?.totals.active_users ?? 0;
  const areas = Object.entries(usage?.feature_area_breakdown ?? {})
    .filter(([, count]) => count > 0)
    .sort(([, left], [, right]) => right - left)
    .map(([area, count]) => ({
      category: usageText.has(`areas.${area}`)
        ? usageText(`areas.${area}`)
        : area,
      count,
    }));
  const topUsers = usage?.top_users ?? [];
  const total = areas.reduce((sum, { count }) => sum + count, 0);

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <FigureTile
          {...questionState}
          label={t("questions")}
          value={asked === undefined ? null : figures.number(asked)}
          href={link("/admin/insights/quality?tab=gaps")}
        />
        <FigureTile
          {...state}
          label={t("people")}
          value={usage ? figures.number(people) : null}
          href={link("/admin/insights/adoption")}
        />
        <FigureTile
          {...questionState}
          label={t("perPerson")}
          value={
            asked && people ? figures.number(Math.round(asked / people)) : null
          }
          emptyHint={t("noQuestions")}
        />
        <FigureTile
          {...state}
          label={t("agents")}
          value={usage ? figures.number(usage.totals.agent_runs) : null}
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <QuestionsChart />
        <ChartFrame
          kind="bar"
          title={t("areas")}
          summary={
            areas[0]
              ? t("areasSummary", {
                  area: areas[0].category,
                  share: figures.percent(areas[0].count / total),
                })
              : ""
          }
          categoryLabel={t("area")}
          series={[{ key: "count", label: t("events") }]}
          rows={areas.map(({ category, count }) => ({
            category,
            values: { count },
          }))}
          isLoading={state.loading}
          error={state.error}
          onRetry={state.onRetry}
          emptyHint={t("noQuestions")}
        />
      </div>
      <Section
        title={t("top")}
        actions={
          <ReportLink href="/admin/insights/usage">{t("all")}</ReportLink>
        }
      >
        <SectionState
          isLoading={state.loading}
          error={state.error}
          onRetry={state.onRetry}
          isEmpty={topUsers.length === 0}
          emptyTitle={t("nobody")}
          emptyDescription={t("noQuestions")}
        >
          <FigureTable
            label={t("top")}
            columns={[
              {
                id: "person",
                header: t("person"),
                cell: (row) => nameOf(row.user_id),
              },
              {
                id: "questions",
                header: t("events"),
                align: "end",
                cell: (row) => figures.number(row.questions),
              },
            ]}
            rows={topUsers}
            rowId={(row) => row.user_id}
          />
        </SectionState>
      </Section>
    </div>
  );
}
