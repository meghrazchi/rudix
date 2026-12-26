"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import { Select } from "@/components/ui/Input";
import {
  getBillingUsageSummary,
  type BillingDateRange,
} from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";

const RANGES: readonly BillingDateRange[] = [
  "7d",
  "30d",
  "90d",
  "billing_period",
];
const GIGABYTE = 1024 ** 3;

const formatted = (
  value: number | null | undefined,
  format: (value: number) => string,
) => (value === null || value === undefined ? null : format(value));

/** What the organization used in a period. */
export function UsageSection() {
  const t = useTranslations("settings.billing.usage");
  const { number, compact, percent, money, seconds } = useFigures();
  const { amount } = useQuotaLabels();
  const [range, setRange] = useState<BillingDateRange>("30d");
  const query = useQuery({
    queryKey: queryKeys.billing.usage(range),
    queryFn: () => getBillingUsageSummary(range),
    retry: false,
  });
  const usage = query.data;
  const tile = {
    error: query.error,
    onRetry: () => void query.refetch(),
    loading: query.isPending,
  };
  return (
    <Section
      title={t("title")}
      description={t("estimate")}
      actions={
        <div className="w-44 shrink-0">
          <Select
            aria-label={t("period")}
            value={range}
            onChange={(event) =>
              setRange(event.target.value as BillingDateRange)
            }
          >
            {RANGES.map((option) => (
              <option key={option} value={option}>
                {t(`ranges.${option}`)}
              </option>
            ))}
          </Select>
        </div>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <FigureTile
          {...tile}
          label={t("cost")}
          value={formatted(usage?.estimated_llm_cost_usd, money)}
          emptyHint={t("noCost")}
        />
        <FigureTile
          {...tile}
          label={t("questions")}
          value={formatted(usage?.questions_asked, number)}
        />
        <FigureTile
          {...tile}
          label={t("documents")}
          value={formatted(usage?.documents_uploaded, number)}
        />
        <FigureTile
          {...tile}
          label={t("storage")}
          value={formatted(usage?.storage_used_gb, (value) =>
            amount("storage_bytes", value * GIGABYTE),
          )}
        />
      </div>
      {usage ? (
        <div className="mt-6">
          <FactList
            facts={[
              {
                label: t("indexed"),
                value: formatted(usage.indexed_documents, number),
              },
              {
                label: t("inputTokens"),
                value: formatted(usage.input_tokens, compact),
              },
              {
                label: t("outputTokens"),
                value: formatted(usage.output_tokens, compact),
              },
              {
                label: t("evaluations"),
                value: formatted(usage.evaluation_runs, number),
              },
              {
                label: t("agentTasks"),
                value: formatted(usage.agent_runs, number),
              },
              {
                label: t("syncs"),
                value: formatted(usage.connector_sync_jobs, number),
              },
              {
                label: t("speed"),
                value: formatted(usage.avg_latency_ms, seconds),
              },
              {
                label: t("confidence"),
                value: formatted(usage.avg_confidence, percent),
              },
            ]}
          />
        </div>
      ) : null}
    </Section>
  );
}
