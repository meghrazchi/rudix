"use client";

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import {
  FigureTable,
  type FigureColumn,
} from "@/components/admin/insights/FigureTable";
import { periodWindows } from "@/components/admin/insights/period";
import { usePeriod } from "@/components/admin/insights/PeriodSelect";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Section } from "@/components/admin/insights/Section";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { useFigures } from "@/components/admin/insights/use-figures";
import {
  AnswerDrawer,
  useWarningLabel,
} from "@/components/reports/AnswerDrawer";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import { DataTable } from "@/components/ui/table/DataTable";
import {
  getAnswerQualityReport,
  type AnswerQualityReport,
  type AnswerQualityRow,
} from "@/lib/api/answer-quality";

const PAGE_SIZE = 25;
const WARNINGS = [
  "missing_citations",
  "stale_source",
  "source_conflict",
  "unsupported_claims_removed",
] as const;

/** How sure answers are, how well sources back them, and which need a look. */
export function QualityReport() {
  const t = useTranslations("reports.quality");
  const trust = useTranslations("answerQuality.trust");
  const figures = useFigures();
  const warningLabel = useWarningLabel();
  const [period] = usePeriod();
  const { current } = periodWindows(period);
  const [filters, setFilters] = useState<{
    confidence: string | null;
    warning: string | null;
  }>({ confidence: null, warning: null });
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const params = {
    ...current,
    confidence: filters.confidence ?? undefined,
    warning: filters.warning ?? undefined,
    page,
    page_size: PAGE_SIZE,
  };
  const report = useQuery({
    queryKey: ["reports", "answer-quality", params],
    queryFn: () => getAnswerQualityReport(params),
    placeholderData: keepPreviousData,
  });
  const share = (value: number | null) =>
    value === null ? "-" : figures.percent(value);
  const filter = (key: keyof typeof filters) => (value: string | null) => {
    setFilters({ ...filters, [key]: value });
    setPage(1);
  };
  return (
    <div className="space-y-6">
      <SectionState
        isLoading={report.isPending}
        error={report.error}
        onRetry={() => void report.refetch()}
      >
        {report.data ? <Figures report={report.data} /> : null}
      </SectionState>
      {report.error ? null : (
        <Section title={t("answers")} description={t("answersHint")}>
          <DataTable<AnswerQualityRow>
            label={t("answers")}
            columns={[
              {
                id: "question",
                header: t("question"),
                cell: (row) => row.question,
              },
              {
                id: "person",
                header: t("person"),
                cell: (row) => row.user_name,
              },
              {
                id: "source",
                header: t("source"),
                cell: (row) => row.source_name ?? "-",
              },
              {
                id: "confidence",
                header: t("confidence"),
                align: "end",
                cell: (row) => share(row.confidence),
              },
              {
                id: "warnings",
                header: t("problems"),
                cell: (row) => row.warnings.map(warningLabel).join(", ") || "-",
              },
              {
                id: "asked",
                header: t("asked"),
                cell: (row) => <RelativeDate value={row.created_at} />,
              },
            ]}
            rows={report.data?.items ?? []}
            rowId={(row) => row.message_id}
            onRowOpen={(row) => setOpen(row.message_id)}
            filters={[
              {
                id: "confidence",
                label: t("confidence"),
                value: filters.confidence,
                onChange: filter("confidence"),
                options: (["high", "medium", "low"] as const).map((value) => ({
                  value,
                  label: trust(`levels.${value}`),
                })),
              },
              {
                id: "warning",
                label: t("problems"),
                value: filters.warning,
                onChange: filter("warning"),
                options: WARNINGS.map((value) => ({
                  value,
                  label: warningLabel(value),
                })),
              },
            ]}
            paging={{
              kind: "pages",
              page,
              pageSize: PAGE_SIZE,
              total: report.data?.pagination.total ?? 0,
              onPageChange: setPage,
            }}
            isLoading={report.isPending}
            emptyTitle={trust("empty")}
            emptyDescription={trust("emptyHint")}
          />
        </Section>
      )}
      {open ? <AnswerDrawer id={open} onClose={() => setOpen(null)} /> : null}
    </div>
  );
}

function Figures({ report }: { report: AnswerQualityReport }) {
  const t = useTranslations("reports.quality");
  const trust = useTranslations("answerQuality.trust");
  const chart = useTranslations("adminOverview.charts");
  const figures = useFigures();
  const warningLabel = useWarningLabel();
  const category = useCategoryLabel();
  const { metrics } = report;
  const share = (value: number | null) =>
    value === null ? null : figures.percent(value);
  const days = report.trends.filter(
    (point) =>
      point.average_confidence !== null ||
      point.average_citation_support !== null,
  );
  const collections = report.low_confidence_by_collection;
  const categories = report.bad_feedback_categories;
  const countColumn = <Row,>(
    header: string,
    pick: (row: Row) => number,
  ): FigureColumn<Row> => ({
    id: "count",
    header,
    align: "end",
    cell: (row) => figures.number(pick(row)),
  });
  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label={trust("answers")}
          value={figures.number(metrics.total_questions)}
        />
        <StatTile
          label={trust("confidence")}
          value={share(metrics.average_confidence)}
          emptyHint={trust("notMeasured")}
        />
        <StatTile
          label={trust("citations")}
          value={share(metrics.average_citation_support)}
          emptyHint={trust("notMeasured")}
        />
        <StatTile
          label={trust("levels.not_found")}
          value={figures.number(metrics.not_found_count)}
        />
      </div>
      <ChartFrame
        kind="line"
        title={trust("scores")}
        summary={trust("scoresHint")}
        categoryLabel={chart("day")}
        series={[
          { key: "confidence", label: trust("confidence") },
          { key: "citations", label: trust("citations") },
        ]}
        rows={days.map((point) => ({
          category: figures.day(point.date),
          values: {
            confidence: point.average_confidence,
            citations: point.average_citation_support,
          },
        }))}
        formatValue={figures.percent}
        emptyHint={trust("notMeasured")}
      />
      <FactList
        facts={[
          ["missing_citations", metrics.missing_citations_count] as const,
          ["stale_source", metrics.stale_source_warning_count] as const,
          ["source_conflict", metrics.source_conflict_count] as const,
          [
            "unsupported_claims_removed",
            metrics.unsupported_claims_removed,
          ] as const,
        ].map(([key, count]) => ({
          label: warningLabel(key),
          value: figures.number(count),
        }))}
      />
      {collections.length + categories.length > 0 ? (
        <div className="grid gap-8 lg:grid-cols-2">
          {collections.length > 0 ? (
            <FigureTable
              label={t("collections")}
              columns={[
                {
                  id: "name",
                  header: t("collections"),
                  cell: (row) => row.collection_name,
                },
                countColumn<(typeof collections)[number]>(
                  trust("answers"),
                  (row) => row.low_confidence_count,
                ),
              ]}
              rows={collections}
              rowId={(row) => row.collection_id ?? row.collection_name}
            />
          ) : null}
          {categories.length > 0 ? (
            <FigureTable
              label={t("ratings")}
              columns={[
                {
                  id: "name",
                  header: t("ratings"),
                  cell: (row) => category(row.category),
                },
                countColumn<(typeof categories)[number]>(
                  trust("answers"),
                  (row) => row.count,
                ),
              ]}
              rows={categories}
              rowId={(row) => row.category}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
