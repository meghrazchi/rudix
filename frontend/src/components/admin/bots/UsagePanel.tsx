"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { HorizontalBarChart } from "@/components/admin/AdminBarChartsLazy";
import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import { getBotUsage } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";

import { AdminQueryError } from "./AdminQueryError";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
} from "./styles";

const DAY_OPTIONS = [7, 30, 90] as const;

const KNOWN_OUTCOMES = new Set([
  "requested",
  "completed",
  "failed",
  "rejected_disabled",
  "rejected_unmapped_user",
  "rejected_inactive_user",
  "rejected_rate_limited",
  "rejected_scope",
]);

export function UsagePanel({ installationId }: { installationId: string }) {
  const t = useTranslations("adminBots.usage");
  const [days, setDays] = useState<number>(30);
  const query = useQuery({
    queryKey: queryKeys.adminBots.usage(installationId, days),
    queryFn: () => getBotUsage(installationId, days),
  });
  const outcomeLabel = (outcome: string) =>
    KNOWN_OUTCOMES.has(outcome) ? t(`outcomes.${outcome}`) : outcome;

  const data = query.data;
  const chart = data
    ? Object.entries(data.totals).map(([outcome, value]) => ({
        label: outcomeLabel(outcome),
        value,
      }))
    : [];
  const lastActivity = data?.last_activity_at
    ? new Date(data.last_activity_at).toLocaleString()
    : null;

  return (
    <section className={CARD_CLASS} aria-labelledby="bot-usage-title">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
        <h2 id="bot-usage-title" className={CARD_TITLE_CLASS}>
          {t("title")}
        </h2>
        <label className={LABEL_CLASS}>
          {t("range")}
          <select
            className={INPUT_CLASS}
            value={days}
            onChange={(event) => setDays(Number(event.target.value))}
          >
            {DAY_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {t("days", { days: option })}
              </option>
            ))}
          </select>
        </label>
      </div>
      {query.isLoading ? (
        <LoadingState compact title={t("loading")} />
      ) : query.isError ? (
        <AdminQueryError
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : !data || chart.length === 0 ? (
        <EmptyState
          compact
          title={t("emptyTitle")}
          description={t("emptyDescription")}
        />
      ) : (
        <div className="space-y-4">
          <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div>
              <dt className={LABEL_CLASS}>{t("requests")}</dt>
              <dd className="text-app-ink text-xl font-semibold">
                {data.total_requests}
              </dd>
            </div>
            <div>
              <dt className={LABEL_CLASS}>{t("distinctUsers")}</dt>
              <dd className="text-app-ink text-xl font-semibold">
                {data.distinct_users}
              </dd>
            </div>
            <div>
              <dt className={LABEL_CLASS}>{t("lastActivity")}</dt>
              <dd className="text-app-ink text-sm font-semibold">
                {lastActivity ?? t("never")}
              </dd>
            </div>
          </dl>
          <HorizontalBarChart data={chart} labelWidth={150} />
        </div>
      )}
    </section>
  );
}
