"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ExportMenu } from "@/components/admin/insights/ExportMenu";
import { periodWindows } from "@/components/admin/insights/period";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { useFigures } from "@/components/admin/insights/use-figures";
import { GapTable } from "@/components/admin/quality/GapTable";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import { queryKeys } from "@/lib/api/query";
import {
  exportQueryAnalytics,
  getQueryAnalyticsSummary,
  getQueryAnalyticsTrends,
  type QueryAnalyticsSummaryResponse,
} from "@/lib/api/query-analytics";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

/** Questions without a good answer (tab of the answer quality page). */
export function AdminQueryAnalyticsPage() {
  const t = useTranslations("answerQuality.gaps");
  const { state } = useAuthSession();
  const allowed = canViewAdminUsage(state.session?.role);
  const [period, setPeriod] = usePeriod();
  const { current, previous } = periodWindows(period);
  const summary = useQuery({
    queryKey: queryKeys.queryAnalytics.summary(current),
    queryFn: () => getQueryAnalyticsSummary(current),
    enabled: allowed,
  });
  const before = useQuery({
    queryKey: queryKeys.queryAnalytics.summary(previous),
    queryFn: () => getQueryAnalyticsSummary(previous),
    enabled: summary.isSuccess,
  });
  if (!allowed || isForbiddenError(summary.error)) {
    return (
      <div className="px-4 py-6 lg:px-8">
        <ForbiddenState
          compact
          title={t("restricted")}
          description={t("restrictedHint")}
          requestId={extractRequestIdFromError(summary.error)}
        />
      </div>
    );
  }
  const { data } = summary;
  return (
    <div className="space-y-6 px-4 py-6 lg:px-8">
      <div className="flex flex-wrap items-center gap-2">
        <PeriodSelect value={period} onChange={setPeriod} />
        <ExportMenu
          formats={["csv"]}
          fileName="query-analytics"
          load={() => exportQueryAnalytics(current)}
        />
      </div>
      <SectionState
        isLoading={summary.isPending}
        error={summary.error}
        onRetry={() => void summary.refetch()}
        isEmpty={data?.enabled === false}
        emptyTitle={t("disabled")}
        emptyDescription={data?.disabled_reason ?? undefined}
      >
        {data ? <Figures now={data} before={before.data} /> : null}
      </SectionState>
      <GapTable window={current} />
      <Trends window={current} categories={data?.top_feedback_categories} />
    </div>
  );
}

function Figures({
  now,
  before,
}: {
  now: QueryAnalyticsSummaryResponse;
  before: QueryAnalyticsSummaryResponse | undefined;
}) {
  const t = useTranslations("answerQuality.gaps");
  const overview = useTranslations("adminOverview");
  const figures = useFigures();
  const hint = overview("empty.questions");
  const any = now.total_queries > 0;
  return (
    <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
      <StatTile
        label={overview("figures.questions")}
        value={any ? figures.number(now.total_queries) : null}
        change={figures.growth(
          now.total_queries,
          before?.total_queries ?? null,
          "up",
        )}
        emptyHint={hint}
      />
      <StatTile
        label={t("uncertain")}
        value={any ? figures.number(now.low_confidence_queries) : null}
        change={figures.growth(
          now.low_confidence_queries,
          before?.low_confidence_queries ?? null,
          "down",
        )}
        emptyHint={hint}
      />
      <StatTile
        label={t("averageConfidence")}
        value={
          now.avg_confidence === null
            ? null
            : figures.percent(now.avg_confidence)
        }
        change={figures.points(
          now.avg_confidence,
          before?.avg_confidence ?? null,
          "up",
        )}
        emptyHint={hint}
      />
      <StatTile
        label={t("negative")}
        value={
          now.negative_feedback_rate === null
            ? null
            : figures.percent(now.negative_feedback_rate)
        }
        change={figures.points(
          now.negative_feedback_rate,
          before?.negative_feedback_rate ?? null,
          "down",
        )}
        emptyHint={t("negativeHint")}
      />
    </div>
  );
}

function Trends({
  window,
  categories = [],
}: {
  window: { from: string; to: string };
  categories?: QueryAnalyticsSummaryResponse["top_feedback_categories"];
}) {
  const t = useTranslations("answerQuality.gaps");
  const overview = useTranslations("adminOverview");
  const figures = useFigures();
  const categoryLabel = useCategoryLabel();
  const trends = useQuery({
    queryKey: queryKeys.queryAnalytics.trends(window),
    queryFn: () => getQueryAnalyticsTrends(window),
  });
  const points = trends.data?.points ?? [];
  const problems = points.reduce(
    (sum, point) => sum + point.low_confidence + point.negative_feedback,
    0,
  );
  const asked = points.some((point) => point.total_queries > 0);
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <ChartFrame
        kind="line"
        title={t("trend")}
        summary={t("trendSummary", { count: problems })}
        categoryLabel={overview("charts.day")}
        series={[
          { key: "questions", label: overview("figures.questions") },
          { key: "uncertain", label: t("uncertain") },
          { key: "negative", label: t("negativeCount") },
        ]}
        rows={
          asked
            ? points.map((point) => ({
                category: figures.day(point.date),
                values: {
                  questions: point.total_queries,
                  uncertain: point.low_confidence,
                  negative: point.negative_feedback,
                },
              }))
            : []
        }
        formatValue={figures.number}
        isLoading={trends.isPending}
        error={trends.error}
        onRetry={() => void trends.refetch()}
        emptyHint={overview("empty.questions")}
      />
      <ChartFrame
        kind="bar"
        title={t("categories")}
        summary={
          categories.length > 0
            ? t("categoriesSummary", {
                category: categoryLabel(categories[0].category),
              })
            : ""
        }
        categoryLabel={t("reason")}
        series={[{ key: "count", label: t("negativeCount") }]}
        rows={categories.map(({ category, count }) => ({
          category: categoryLabel(category),
          values: { count },
        }))}
        formatValue={figures.number}
        emptyHint={t("negativeHint")}
      />
    </div>
  );
}
