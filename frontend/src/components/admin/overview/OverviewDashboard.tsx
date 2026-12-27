"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";
import type { UseQueryResult } from "@tanstack/react-query";

import { FigureTile } from "@/components/admin/insights/FigureTile";
import {
  PeriodSelect,
  usePeriod,
  usePeriodLink,
} from "@/components/admin/insights/PeriodSelect";
import {
  useFigures,
  type Figures,
} from "@/components/admin/insights/use-figures";
import {
  GAPS_HREF,
  OpenQuestions,
} from "@/components/admin/overview/OpenQuestions";
import { peakRow } from "@/components/admin/overview/overview-data";
import {
  useOverviewData,
  type OverviewData,
} from "@/components/admin/overview/use-overview-data";
import { DashboardTemplate } from "@/components/templates/DashboardTemplate";
import { Button } from "@/components/ui/Button";
import { ChartFrame } from "@/components/ui/ChartFrame";
import type { ChartRow } from "@/components/ui/charts/types";

type Translator = ReturnType<typeof useTranslations<"adminOverview">>;
type LoadedQuery = Pick<UseQueryResult, "isPending" | "error" | "refetch">;
type Parts = {
  data: OverviewData;
  t: Translator;
  figures: Figures;
  /** Keeps the chosen period on the page behind a figure. */
  link: (path: string) => string;
};

function overviewTiles({ data, t, figures, link }: Parts): ReactNode[] {
  const { questions, usage, quality } = data;
  const state = ({ query }: { query: LoadedQuery }) => ({
    loading: query.isPending,
    error: query.error,
    onRetry: () => void query.refetch(),
  });
  const shown = (value: number | null, format: (value: number) => string) =>
    value === null ? null : format(value);
  // The server keeps the quality of an answer apart from the question, so
  // there can be questions without any record of how they were answered.
  const asked = questions.total.value !== null;
  return [
    <FigureTile
      key="questions"
      {...state(questions)}
      label={t("figures.questions")}
      value={shown(questions.total.value, figures.number)}
      change={figures.growth(
        questions.total.value,
        questions.total.previous,
        "up",
      )}
      emptyHint={t("empty.questions")}
      href={link(GAPS_HREF)}
    />,
    <FigureTile
      key="people"
      {...state(usage)}
      label={t("figures.people")}
      value={shown(usage.people.value, figures.number)}
      change={figures.growth(usage.people.value, usage.people.previous, "up")}
      emptyHint={t("empty.people")}
      href={link("/admin/insights/adoption")}
    />,
    <FigureTile
      key="answered"
      {...state(quality)}
      label={t("figures.answered")}
      value={shown(quality.now.answered, figures.percent)}
      change={figures.points(
        quality.now.answered,
        quality.before.answered,
        "up",
      )}
      emptyHint={t(asked ? "empty.notRecorded" : "empty.questions")}
      href={link("/admin/insights/quality")}
    />,
    <FigureTile
      key="cost"
      {...state(usage)}
      label={t("figures.cost")}
      value={shown(usage.cost.value, figures.money)}
      // Higher cost is neither good nor bad on its own.
      change={figures.growth(usage.cost.value, usage.cost.previous)}
      emptyHint={t("empty.cost")}
      href={link("/admin/insights/usage")}
    />,
  ];
}

function overviewCharts({ data, t, figures, link }: Parts): ReactNode[] {
  const { questions, usage, quality, unit } = data;
  const state = ({ query }: { query: LoadedQuery }) => ({
    isLoading: query.isPending,
    error: query.error,
    onRetry: () => void query.refetch(),
  });
  const labelled = (rows: readonly ChartRow[]) =>
    rows.map((row) => ({ ...row, category: figures.day(row.category) }));
  const summary = (
    rows: readonly ChartRow[],
    key: string,
    describe: (peak: { day: string; value: number }) => string,
  ) => {
    if (rows.length === 0) return "";
    const peak = peakRow(rows, key);
    return describe({
      day: figures.day(peak.category),
      value: peak.values[key] as number,
    });
  };
  const details = (path: string) => (
    <Button variant="ghost" size="sm" href={link(path)}>
      {t("details")}
    </Button>
  );
  const categoryLabel = t(unit === "day" ? "charts.day" : "charts.week");
  // Without any cost (local models) a row of zeros says nothing.
  const costRows = usage.topModel ? usage.rows : [];
  // The figure above already says when no answer quality was recorded.
  const hasQuality = !quality.query.isSuccess || quality.rows.length > 0;
  return [
    <ChartFrame
      key="questions"
      kind="line"
      title={t("charts.questions")}
      summary={summary(questions.rows, "questions", ({ day, value }) =>
        t(`charts.questionsPeak.${unit}`, { day, count: value }),
      )}
      categoryLabel={categoryLabel}
      series={[{ key: "questions", label: t("figures.questions") }]}
      rows={labelled(questions.rows)}
      formatValue={figures.compact}
      {...state(questions)}
      emptyHint={t("empty.questions")}
      actions={details(GAPS_HREF)}
    />,
    <ChartFrame
      key="people"
      kind="line"
      title={t("charts.people")}
      summary={summary(usage.rows, "people", ({ day, value }) =>
        t(`charts.peoplePeak.${unit}`, { day, count: value }),
      )}
      categoryLabel={categoryLabel}
      series={[{ key: "people", label: t("figures.people") }]}
      rows={labelled(usage.rows)}
      formatValue={figures.compact}
      {...state(usage)}
      emptyHint={t("empty.people")}
      actions={details("/admin/insights/adoption")}
    />,
    <ChartFrame
      key="cost"
      kind="bar"
      title={t("charts.cost")}
      summary={
        usage.topModel
          ? t("charts.costTop", {
              model: usage.topModel.name,
              share: figures.percent(usage.topModel.share),
            })
          : ""
      }
      categoryLabel={categoryLabel}
      series={[{ key: "cost", label: t("figures.cost") }]}
      rows={labelled(costRows)}
      formatValue={figures.money}
      {...state(usage)}
      emptyHint={t("empty.cost")}
      actions={details("/admin/insights/usage")}
    />,
    hasQuality ? (
      <ChartFrame
        key="quality"
        kind="line"
        title={t("charts.quality")}
        summary={t("charts.qualitySummary", {
          answered: figures.percent(quality.now.answered ?? 0),
          trust: figures.percent(quality.now.highTrust ?? 0),
        })}
        categoryLabel={categoryLabel}
        series={[
          { key: "answered", label: t("figures.answered") },
          { key: "highTrust", label: t("charts.highTrust") },
        ]}
        rows={labelled(quality.rows)}
        formatValue={figures.percent}
        {...state(quality)}
        actions={details("/admin/insights/quality")}
      />
    ) : null,
  ];
}

/** The console start page of an owner or admin. */
export function OverviewDashboard({
  title,
  description,
  attention,
}: {
  title: string;
  description: string;
  attention: ReactNode;
}) {
  const t = useTranslations("adminOverview");
  const figures = useFigures();
  const [period, setPeriod] = usePeriod();
  const link = usePeriodLink();
  const data = useOverviewData(period);
  const parts: Parts = {
    data,
    t,
    figures,
    link,
  };
  // The figures already say how to start; four empty charts add nothing.
  const isNew = [data.questions, data.usage, data.quality].every(
    ({ query, rows }) => query.isSuccess && rows.length === 0,
  );
  return (
    <DashboardTemplate
      title={title}
      description={description}
      actions={<PeriodSelect value={period} onChange={setPeriod} />}
      attention={attention}
      stats={overviewTiles(parts)}
      charts={isNew ? undefined : overviewCharts(parts)}
    >
      <OpenQuestions />
    </DashboardTemplate>
  );
}
