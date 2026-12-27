"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  CONFIDENCE_COLORS,
  THREAT_COLORS,
} from "@/components/protect/day-series";
import { DayBreakdown } from "@/components/protect/DayBreakdown";
import { Notice } from "@/components/admin/kit/Notice";
import { FigureTable } from "@/components/admin/insights/FigureTable";
import { periodWindows } from "@/components/admin/insights/period";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { Section } from "@/components/admin/insights/Section";
import { QueryView } from "@/components/protect/parts";
import { ProtectPage } from "@/components/protect/ProtectShell";
import { EmptyState } from "@/components/states/EmptyState";
import {
  getIssueTrends,
  getProtectSettings,
  getSourceTrends,
  getTopicTrends,
} from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import { THREAT_TYPES } from "@/lib/schemas/ai-security";

export function AgentInsightsPage() {
  const t = useTranslations("protect");
  const format = useFormatter();
  const [period, setPeriod] = usePeriod();
  const { days } = periodWindows(period);
  const keys = protectKeys;
  const settings = useQuery({
    queryKey: keys.settings,
    queryFn: getProtectSettings,
  });
  const trends = useQuery({
    queryKey: keys.insights("trends", days),
    queryFn: () => getIssueTrends(days),
  });
  const topics = useQuery({
    queryKey: keys.insights("topics", days),
    queryFn: () => getTopicTrends(days),
  });
  const sources = useQuery({
    queryKey: keys.insights("agents", days),
    queryFn: () => getSourceTrends(days),
  });

  return (
    <ProtectPage
      page="agentInsights"
      description={t("description")}
      actions={<PeriodSelect value={period} onChange={setPeriod} />}
    >
      {settings.data && !settings.data.monitoring_enabled ? (
        <Notice tone="warning">{t("insights.monitoringOff")}</Notice>
      ) : null}

      <Section
        title={t("insights.issuesTitle")}
        description={t("insights.issuesDescription")}
      >
        <QueryView query={trends}>
          {(data) => (
            <>
              <p className="mb-3 text-3xl font-bold">
                {format.number(data.total)}
              </p>
              <DayBreakdown
                days={data.days.map((item) => ({
                  day: item.day,
                  values: item.by_threat_type,
                }))}
                series={THREAT_TYPES.map((key) => ({
                  key,
                  label: t(`threat.${key}`),
                  color: THREAT_COLORS[key],
                }))}
              />
            </>
          )}
        </QueryView>
      </Section>

      <Section
        title={t("insights.sourcesTitle")}
        description={t("insights.sourcesDescription")}
      >
        <QueryView query={sources}>
          {(data) =>
            data.sources.length === 0 ? (
              <EmptyState compact title={t("insights.noIssues")} />
            ) : (
              <FigureTable
                label={t("insights.sourcesTitle")}
                rows={data.sources.flatMap((source) =>
                  source.policies.map((policy, index) => ({
                    id: `${source.source}-${index}`,
                    source: source.source,
                    policy,
                  })),
                )}
                rowId={(row) => row.id}
                columns={[
                  {
                    id: "source",
                    header: t("issues.source"),
                    cell: (row) => t(`source.${row.source}`),
                  },
                  {
                    id: "policy",
                    header: t("issues.policy"),
                    cell: (row) =>
                      row.policy.name ?? t("insights.deletedPolicy"),
                  },
                  {
                    id: "issues",
                    header: t("nav.issues"),
                    align: "end",
                    cell: (row) => format.number(row.policy.issues),
                  },
                ]}
              />
            )
          }
        </QueryView>
      </Section>

      <Section
        title={t("insights.topicsTitle")}
        description={t("insights.topicsDescription")}
      >
        <QueryView query={topics}>
          {(data) =>
            data.topics.length === 0 ? (
              <EmptyState
                compact
                title={t("insights.noTopics")}
                action={
                  <Link
                    href="/protect/detectors"
                    className="app-focus text-app-accent rounded font-medium hover:underline"
                  >
                    {t("insights.openDetectors")}
                  </Link>
                }
              />
            ) : (
              <div className="space-y-5">
                <DayBreakdown
                  days={data.days.map(({ day, high, medium }) => ({
                    day,
                    values:
                      high === null || medium === null
                        ? null
                        : { high, medium },
                  }))}
                  series={(["high", "medium"] as const).map((key) => ({
                    key,
                    label: t(`confidence.${key}`),
                    color: CONFIDENCE_COLORS[key],
                  }))}
                />
                <ul className="divide-app-border divide-y text-sm">
                  {data.topics.map((topic) => (
                    <li
                      key={topic.topic_id}
                      className="flex justify-between gap-4 py-2"
                    >
                      <span>{topic.name ?? t("insights.deletedTopic")}</span>
                      <span className="tabular-nums">
                        {format.number(topic.high + topic.medium)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )
          }
        </QueryView>
      </Section>
    </ProtectPage>
  );
}
