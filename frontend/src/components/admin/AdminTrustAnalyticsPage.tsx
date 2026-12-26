"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { periodWindows } from "@/components/admin/insights/period";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { shares, trendRows } from "@/components/admin/quality/quality-data";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import { queryKeys } from "@/lib/api/query";
import {
  getTrustAnalytics,
  type TrustAnalyticsResponse,
} from "@/lib/api/trust_analytics";
import { isForbiddenError } from "@/lib/forbidden";

/** How far answers can be trusted (tab of the answer quality page). */
export function AdminTrustAnalyticsPage() {
  const t = useTranslations("answerQuality.trust");
  const [period, setPeriod] = usePeriod();
  const { current, previous } = periodWindows(period);
  const now = useQuery({
    queryKey: queryKeys.admin.trustAnalytics(current),
    queryFn: () => getTrustAnalytics(current),
  });
  const before = useQuery({
    queryKey: queryKeys.admin.trustAnalytics(previous),
    queryFn: () => getTrustAnalytics(previous),
    enabled: now.isSuccess,
  });
  const share = shares(now.data);
  if (isForbiddenError(now.error)) {
    return (
      <div className="px-4 py-6 lg:px-8">
        <ForbiddenState compact />
      </div>
    );
  }
  return (
    <div className="space-y-6 px-4 py-6 lg:px-8">
      <PeriodSelect value={period} onChange={setPeriod} />
      <SectionState
        isLoading={now.isPending}
        error={now.error}
        onRetry={() => void now.refetch()}
        isEmpty={now.data?.total_answers === 0}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
      >
        {share && now.data ? (
          <Report now={now.data} share={share} earlier={shares(before.data)} />
        ) : null}
      </SectionState>
    </div>
  );
}

function Report({
  now,
  share,
  earlier,
}: {
  now: TrustAnalyticsResponse;
  share: NonNullable<ReturnType<typeof shares>>;
  earlier: ReturnType<typeof shares>;
}) {
  const t = useTranslations("answerQuality.trust");
  const overview = useTranslations("adminOverview");
  const figures = useFigures();
  const rows = trendRows(now.daily_trends ?? [], figures.day);
  const dayLabel = overview("charts.day");
  const percent = (value: number | null | undefined) =>
    value == null ? null : figures.percent(value);

  const tile = (
    key: "answered" | "highTrust" | "confidence" | "citations",
    hint?: string,
  ) => (
    <StatTile
      label={t(key)}
      value={percent(share[key])}
      change={figures.points(share[key], earlier?.[key] ?? null, "up")}
      emptyHint={hint}
    />
  );
  const levels = (
    ["high", "medium", "low", "warning", "not_found"] as const
  ).map((level) => ({
    category: t(`levels.${level}`),
    values: { answers: now.trust_distribution[`${level}_count`] },
  }));
  const warnings = (
    [
      "stale_source",
      "conflict",
      "ocr",
      "extraction",
      "processing",
      "evidence_quality",
      "citation_validation_failed",
    ] as const
  )
    .map((kind) => ({
      name: t(`warnings.${kind}`),
      count: now.warnings[`${kind}_count`],
    }))
    .filter(({ count }) => count > 0)
    .sort((left, right) => right.count - left.count);

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        {tile("answered")}
        {tile("highTrust")}
        {tile("confidence", t("notMeasured"))}
        {tile("citations", t("notMeasured"))}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartFrame
          kind="line"
          title={overview("charts.quality")}
          summary={overview("charts.qualitySummary", {
            answered: figures.percent(share.answered),
            trust: figures.percent(share.highTrust),
          })}
          categoryLabel={dayLabel}
          series={[
            { key: "answered", label: t("answered") },
            { key: "highTrust", label: t("highTrust") },
          ]}
          rows={rows}
          formatValue={figures.percent}
        />
        <ChartFrame
          kind="line"
          title={t("scores")}
          summary={t("scoresHint")}
          categoryLabel={dayLabel}
          series={[
            { key: "confidence", label: t("confidence") },
            { key: "citations", label: t("citations") },
          ]}
          rows={rows}
          formatValue={figures.percent}
        />
        <ChartFrame
          kind="bar"
          title={t("distribution")}
          summary={t("distributionHint", { count: now.total_answers })}
          categoryLabel={t("level")}
          series={[{ key: "answers", label: t("answers") }]}
          rows={levels}
          formatValue={figures.number}
        />
        <ChartFrame
          kind="bar"
          title={t("warningsTitle")}
          summary={
            warnings.length > 0
              ? t("warningsSummary", { warning: warnings[0].name })
              : ""
          }
          categoryLabel={t("warning")}
          series={[{ key: "answers", label: t("answers") }]}
          rows={warnings.map(({ name, count }) => ({
            category: name,
            values: { answers: count },
          }))}
          formatValue={figures.number}
          emptyHint={t("noWarnings")}
        />
      </div>
      <Section title={t("more")}>
        <FactList
          facts={[
            { label: t("answers"), value: figures.number(now.total_answers) },
            {
              label: t("conflictRate"),
              value: percent(now.conflict_detection_rate),
            },
            {
              label: t("claimsRemoved"),
              value: figures.number(now.unsupported_claims_removed_total),
            },
            {
              label: t("verification"),
              value: percent(now.avg_verification_support_score),
            },
            {
              label: t("langfuse"),
              value: now.langfuse.enabled
                ? t("traces", { count: now.langfuse.traces_linked_count })
                : t("notConnected"),
            },
          ]}
        />
      </Section>
    </div>
  );
}
