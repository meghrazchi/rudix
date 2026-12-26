"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Facts, Section } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { wordFor } from "@/components/admin/kit/words";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { getBotUsage } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";

const DAYS = [7, 30, 90];
const OUTCOMES = [
  "requested",
  "completed",
  "failed",
  "rejected_disabled",
  "rejected_unmapped_user",
  "rejected_inactive_user",
  "rejected_rate_limited",
  "rejected_scope",
];

/** Questions asked through one bot. */
export function BotUsagePanel({ installationId }: { installationId: string }) {
  const t = useTranslations("adminBots.usage");
  const [days, setDays] = useState(30);
  const query = useQuery({
    queryKey: queryKeys.adminBots.usage(installationId, days),
    queryFn: () => getBotUsage(installationId, days),
  });
  const data = query.data;
  const outcomes = Object.entries(data?.totals ?? {});
  return (
    <Section
      title={t("title")}
      actions={
        <Field label={t("range")} hideLabel>
          <Select
            value={days}
            onChange={(event) => setDays(Number(event.target.value))}
          >
            {DAYS.map((option) => (
              <option key={option} value={option}>
                {t("days", { days: option })}
              </option>
            ))}
          </Select>
        </Field>
      }
    >
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={outcomes.length === 0}
        emptyTitle={t("empty")}
        emptyDescription={t("emptyHint")}
      >
        {data ? (
          <Facts
            columns={3}
            items={[
              {
                label: t("questions"),
                value: data.total_requests.toLocaleString(),
              },
              {
                label: t("people"),
                value: data.distinct_users.toLocaleString(),
              },
              {
                label: t("last"),
                value: <When value={data.last_activity_at} />,
              },
              ...outcomes
                .filter(([outcome]) => outcome !== "requested")
                .map(([outcome, count]) => ({
                  label: wordFor(OUTCOMES, outcome, (known) =>
                    t(`outcomes.${known}`),
                  ),
                  value: count.toLocaleString(),
                })),
            ]}
          />
        ) : null}
      </SectionState>
    </Section>
  );
}
