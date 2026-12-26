"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  CONFIDENCE_COLORS,
  THREAT_COLORS,
} from "@/components/protect/day-series";
import { DayBreakdown } from "@/components/protect/DayBreakdown";
import { Card, Note, QueryView } from "@/components/protect/ui";
import { EmptyState } from "@/components/states/EmptyState";
import {
  getIssueTrends,
  getProtectSettings,
  getSourceTrends,
  getTopicTrends,
} from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import { THREAT_TYPES } from "@/lib/schemas/ai-security";

const PERIODS = [7, 30, 90];
const TABLE_CELL = "border-t border-app-border p-2";

export function AgentInsightsPage() {
  const t = useTranslations("protect");
  const format = useFormatter();
  const [days, setDays] = useState(30);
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
    <div className="space-y-6">
      {settings.data && !settings.data.monitoring_enabled ? (
        <Note>{t("insights.monitoringOff")}</Note>
      ) : null}
      <fieldset className="flex flex-wrap items-center gap-2">
        <legend className="sr-only">{t("insights.period")}</legend>
        {PERIODS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={days === value}
            onClick={() => setDays(value)}
            className={`rounded-lg border px-3 py-1.5 text-sm font-semibold ${
              days === value
                ? "border-app-accent bg-app-accent-soft text-app-accent"
                : "border-app-border-control bg-app-surface text-app-ink"
            }`}
          >
            {t("insights.lastDays", { count: value })}
          </button>
        ))}
      </fieldset>

      <Card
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
      </Card>

      <Card
        title={t("insights.sourcesTitle")}
        description={t("insights.sourcesDescription")}
      >
        <QueryView query={sources}>
          {(data) =>
            data.sources.length === 0 ? (
              <EmptyState compact title={t("insights.noIssues")} />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr>
                      <th scope="col" className="p-2 text-start">
                        {t("issues.source")}
                      </th>
                      <th scope="col" className="p-2 text-start">
                        {t("issues.policy")}
                      </th>
                      <th scope="col" className="p-2 text-end">
                        {t("nav.issues")}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.sources.flatMap((source) =>
                      source.policies.map((policy, index) => (
                        <tr key={`${source.source}-${index}`}>
                          <td className={TABLE_CELL}>
                            {t(`source.${source.source}`)}
                          </td>
                          <td className={TABLE_CELL}>
                            {policy.name ?? t("insights.deletedPolicy")}
                          </td>
                          <td className={`${TABLE_CELL} text-end tabular-nums`}>
                            {format.number(policy.issues)}
                          </td>
                        </tr>
                      )),
                    )}
                  </tbody>
                </table>
              </div>
            )
          }
        </QueryView>
      </Card>

      <Card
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
                    className="text-app-accent font-semibold underline"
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
      </Card>
    </div>
  );
}
