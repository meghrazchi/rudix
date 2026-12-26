"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import { UsageBar } from "@/components/settings/billing/UsageBar";
import { SectionState } from "@/components/ui/SectionState";
import {
  getBillingQuotas,
  type BillingPlanInfo,
  type BillingQuota,
} from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";

type Limit = Pick<BillingQuota, "resource" | "used" | "limit">;

const GIGABYTE = 1024 ** 3;

function LimitList({ limits }: { limits: readonly Limit[] }) {
  const { nameOf, amount } = useQuotaLabels();
  return (
    <ul className="grid gap-x-10 gap-y-5 md:grid-cols-2">
      {limits.map(({ resource, used, limit }) => (
        <UsageBar
          key={resource}
          label={nameOf(resource)}
          used={used}
          limit={limit}
          // The billing answer counts storage in gigabytes.
          format={(value) =>
            amount(
              resource,
              resource === "storage_bytes" ? value * GIGABYTE : value,
            )
          }
        />
      ))}
    </ul>
  );
}

/** Every limit of the organization with how much of it is used. */
export function LimitsSection() {
  const t = useTranslations("settings.billing.limits");
  const query = useQuery({
    queryKey: queryKeys.billing.quotas,
    queryFn: getBillingQuotas,
    retry: false,
  });
  const limits = query.data ?? [];
  return (
    <Section title={t("title")} description={t("alerts")}>
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={limits.length === 0}
        emptyTitle={t("empty")}
      >
        <LimitList limits={limits} />
      </SectionState>
    </Section>
  );
}

/** The three limits that come with the plan, without the full list. */
export function PlanLimits({ plan }: { plan: BillingPlanInfo }) {
  const t = useTranslations("settings.billing.limits");
  const limits = (
    [
      ["seats", plan.seats_used, plan.seats_included],
      [
        "questions",
        plan.monthly_questions_used,
        plan.monthly_questions_included,
      ],
      ["storage_bytes", plan.storage_used_gb, plan.storage_included_gb],
    ] as const
  ).map(([resource, used, limit]) => ({
    resource,
    used: used ?? 0,
    limit: limit ?? null,
  }));
  return (
    <Section title={t("title")} description={t("alerts")}>
      <LimitList limits={limits} />
    </Section>
  );
}
