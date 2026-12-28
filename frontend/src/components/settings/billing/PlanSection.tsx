"use client";

import { useLocale, useTranslations } from "next-intl";
import type { UseQueryResult } from "@tanstack/react-query";

import { FactList, type Fact } from "@/components/admin/insights/FactList";
import { Section } from "@/components/admin/insights/Section";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import type { BillingPlanInfo } from "@/lib/api/billing";
import { formatDate } from "@/lib/i18n-format";

/** The plan and what its state means, in words. */
export function PlanSection({
  query,
  withoutProvider,
}: {
  query: UseQueryResult<BillingPlanInfo>;
  /** The server then fills name, cycle and renewal date with placeholders. */
  withoutProvider: boolean;
}) {
  const t = useTranslations("settings.billing.plan");
  const locale = useLocale() as SupportedLocale;
  const plan = query.data;
  const facts: Fact[] = [];
  if (plan && !withoutProvider) {
    if (plan.billing_cycle) {
      facts.push({ label: t("billingCycle"), value: t(plan.billing_cycle) });
    }
    if (plan.trial_end_date) {
      facts.push({
        label: t("trialEnds"),
        value: formatDate(plan.trial_end_date, locale),
      });
    } else if (plan.renewal_date) {
      facts.push({
        label: t("renewsOn"),
        value: formatDate(plan.renewal_date, locale),
      });
    }
  }
  return (
    <Section title={t("title")}>
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {plan ? (
          <div className="space-y-4">
            <div>
              <p className="text-app-ink text-lg font-semibold">
                {withoutProvider ? t("withoutProvider") : plan.plan_name}
              </p>
              <p className="text-app-ink-muted text-sm">
                {withoutProvider
                  ? t("withoutProviderHint")
                  : t(`status.${plan.status}`)}
              </p>
            </div>
            {facts.length > 0 ? <FactList facts={facts} /> : null}
          </div>
        ) : null}
      </SectionState>
    </Section>
  );
}
