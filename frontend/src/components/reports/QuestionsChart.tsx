"use client";

import { useTranslations } from "next-intl";

import { useFigures } from "@/components/admin/insights/use-figures";
import { useQuestions } from "@/components/reports/report-queries";
import { ChartFrame } from "@/components/ui/ChartFrame";

/** Questions of each day, with the busiest day in words. */
export function QuestionsChart() {
  const t = useTranslations("adminOverview.charts");
  const report = useTranslations("reports.overview");
  const figures = useFigures();
  const { data, loading, error, onRetry } = useQuestions();
  const points = data?.points ?? [];
  const peak = points.reduce(
    (best, point) =>
      point.total_queries > best.count
        ? { count: point.total_queries, date: point.date }
        : best,
    { count: 0, date: "" },
  );
  return (
    <ChartFrame
      kind="line"
      title={t("questions")}
      summary={
        peak.count
          ? t("questionsPeak.day", {
              day: figures.day(peak.date),
              count: peak.count,
            })
          : ""
      }
      categoryLabel={t("day")}
      series={[{ key: "questions", label: report("questions") }]}
      rows={
        peak.count
          ? points.map((point) => ({
              category: figures.day(point.date),
              values: { questions: point.total_queries },
            }))
          : []
      }
      isLoading={loading}
      error={error}
      onRetry={onRetry}
      emptyHint={report("noQuestions")}
    />
  );
}
