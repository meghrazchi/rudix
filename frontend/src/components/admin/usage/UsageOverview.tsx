"use client";

import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import {
  peakRow,
  topCostModel,
  usageRows,
} from "@/components/admin/overview/overview-data";
import type { UsageData } from "@/components/admin/usage/use-usage-data";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { StatTile } from "@/components/ui/StatTile";
import type { UsageDashboardResponse } from "@/lib/api/admin-usage";

const tokens = (value: { input_tokens: number; output_tokens: number }) =>
  value.input_tokens + value.output_tokens;

/** Key figures, four charts and the smaller figures of the period. */
export function UsageOverview({ data }: { data: UsageData }) {
  const t = useTranslations("adminUsage");
  const empty = useTranslations("adminOverview.empty");
  const { usage } = data;
  return (
    <SectionState
      isLoading={usage.isPending}
      error={usage.error}
      onRetry={() => void usage.refetch()}
      isEmpty={usage.data?.series.length === 0}
      emptyTitle={t("noEvents")}
      emptyDescription={empty("people")}
    >
      {usage.data ? <Figures data={data} now={usage.data} /> : null}
    </SectionState>
  );
}

function Figures({
  data,
  now,
}: {
  data: UsageData;
  now: UsageDashboardResponse;
}) {
  const t = useTranslations("adminUsage");
  const chart = useTranslations("adminOverview.charts");
  const empty = useTranslations("adminOverview.empty");
  const areaName = (area: string) =>
    t.has(`areas.${area}`) ? t(`areas.${area}`) : area;
  const figures = useFigures();
  const { totals } = now;
  const before = data.before?.totals;
  const rows = usageRows(now, data.window, data.unit);
  const labelled = rows.map((row) => ({
    ...row,
    category: figures.day(row.category),
  }));
  const peak = peakRow(rows, "people");
  const topModel = topCostModel(now);
  const areas = Object.entries(now.feature_area_breakdown ?? {})
    .filter(([, count]) => count > 0)
    .sort(([, left], [, right]) => right - left);
  const events = areas.reduce((sum, [, count]) => sum + count, 0);
  const latency = totals.avg_latency_ms ?? null;
  const categoryLabel = chart(data.unit === "day" ? "day" : "week");
  const facts: [string, number][] = [
    [t("chatEvents"), totals.questions_asked],
    [t("agentRuns"), totals.agent_runs],
    [t("evalRuns"), totals.evaluation_runs],
    [t("apiCalls"), totals.api_calls],
    [t("documents"), totals.documents],
    [t("documentsReady"), totals.indexed_documents],
    [t("chunks"), totals.total_chunks],
    [t("indexingJobs"), totals.indexing_jobs],
    [t("failedJobs"), totals.failed_indexing_jobs],
  ];

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label={t("cost")}
          value={figures.money(totals.estimated_cost_usd)}
          change={figures.growth(
            totals.estimated_cost_usd,
            before?.estimated_cost_usd ?? null,
          )}
        />
        <StatTile
          label={t("activeUsers")}
          value={figures.number(totals.active_users)}
          change={figures.growth(
            totals.active_users,
            before?.active_users ?? null,
            "up",
          )}
        />
        <StatTile
          label={t("tokens")}
          value={figures.compact(tokens(totals))}
          change={figures.growth(
            tokens(totals),
            before ? tokens(before) : null,
          )}
        />
        <StatTile
          label={t("latency")}
          value={latency === null ? null : figures.seconds(latency)}
          change={figures.growth(
            latency,
            before?.avg_latency_ms ?? null,
            "down",
          )}
          emptyHint={empty("questions")}
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartFrame
          categoryLabel={categoryLabel}
          kind="bar"
          title={chart("cost")}
          summary={
            topModel
              ? chart("costTop", {
                  model: topModel.name,
                  share: figures.percent(topModel.share),
                })
              : ""
          }
          series={[{ key: "cost", label: t("cost") }]}
          rows={topModel ? labelled : []}
          formatValue={figures.money}
          emptyHint={empty("cost")}
        />
        <ChartFrame
          categoryLabel={categoryLabel}
          kind="line"
          title={chart("people")}
          summary={chart(`peoplePeak.${data.unit}`, {
            day: figures.day(peak.category),
            count: peak.values.people as number,
          })}
          series={[{ key: "people", label: t("activeUsers") }]}
          rows={labelled}
          formatValue={figures.compact}
        />
        <ChartFrame
          categoryLabel={categoryLabel}
          kind="line"
          title={t("tokensOverTime")}
          summary={t("tokensSummary", {
            read: figures.compact(totals.input_tokens),
            written: figures.compact(totals.output_tokens),
          })}
          series={[
            { key: "input", label: t("tokensIn") },
            { key: "output", label: t("tokensOut") },
          ]}
          rows={labelled}
          formatValue={figures.compact}
          emptyHint={empty("questions")}
        />
        <ChartFrame
          kind="bar"
          title={t("featureBreakdown")}
          summary={
            events > 0
              ? t("areaSummary", {
                  area: areaName(areas[0][0]),
                  share: figures.percent(areas[0][1] / events),
                })
              : ""
          }
          categoryLabel={t("feature")}
          series={[{ key: "events", label: t("events") }]}
          rows={areas.map(([area, count]) => ({
            category: areaName(area),
            values: { events: count },
          }))}
          formatValue={figures.compact}
          emptyHint={empty("people")}
        />
      </div>
      <Section title={t("more")}>
        <FactList
          facts={[
            ...facts.map(([label, value]) => ({
              label,
              value: figures.number(value),
            })),
            {
              label: t("confidence"),
              value:
                totals.avg_confidence == null
                  ? null
                  : figures.percent(totals.avg_confidence),
            },
          ]}
        />
      </Section>
    </div>
  );
}
