"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import { usePeriodLink } from "@/components/admin/insights/PeriodSelect";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ReportLink } from "@/components/reports/ReportLink";
import { useGaps, useQuestions } from "@/components/reports/report-queries";
import { SectionState } from "@/components/ui/SectionState";

/** Topics people ask about without getting a good answer. */
export function GapsReport() {
  const t = useTranslations("reports.gaps");
  const quality = useTranslations("answerQuality.gaps");
  const figures = useFigures();
  const link = usePeriodLink();
  const { data: gaps, ...state } = useGaps();
  const { data: questions, ...questionState } = useQuestions();
  const items = [...(gaps?.items ?? [])].sort(
    (left, right) => right.occurrence_count - left.occurrence_count,
  );
  const sum = (field: "unanswered" | "low_confidence") =>
    questions
      ? figures.number(
          questions.points.reduce((total, point) => total + point[field], 0),
        )
      : null;
  const reason = (type: string) =>
    quality.has(`types.${type}`) ? quality(`types.${type}`) : type;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-3">
        <FigureTile
          {...state}
          label={t("open")}
          value={gaps ? figures.number(gaps.total) : null}
        />
        <FigureTile
          {...questionState}
          label={t("unanswered")}
          value={sum("unanswered")}
          href={link("/admin/insights/quality?tab=gaps")}
        />
        <FigureTile
          {...questionState}
          label={quality("uncertain")}
          value={sum("low_confidence")}
          href={link("/admin/insights/quality?tab=gaps")}
        />
      </div>
      <Section
        title={t("title")}
        description={
          items[0] ? t("largest", { topic: items[0].topic_label }) : null
        }
        actions={
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <ReportLink href="/documents">{t("add")}</ReportLink>
            <ReportLink href={link("/admin/insights/quality?tab=gaps")}>
              {t("work")}
            </ReportLink>
          </div>
        }
      >
        <SectionState
          isLoading={state.loading}
          error={state.error}
          onRetry={state.onRetry}
          isEmpty={items.length === 0}
          emptyTitle={quality("empty")}
          emptyDescription={t("emptyHint")}
        >
          <FigureTable
            label={t("title")}
            columns={[
              {
                id: "topic",
                header: quality("topic"),
                cell: (row) => row.topic_label,
              },
              {
                id: "example",
                header: quality("example"),
                wideOnly: true,
                cell: (row) => row.example_query ?? "-",
              },
              {
                id: "reason",
                header: quality("reason"),
                wideOnly: true,
                cell: (row) => reason(row.gap_type),
              },
              {
                id: "asked",
                header: quality("asked"),
                align: "end",
                cell: (row) => figures.number(row.occurrence_count),
              },
            ]}
            rows={items}
            rowId={(row) => row.gap_id}
          />
        </SectionState>
      </Section>
    </div>
  );
}
