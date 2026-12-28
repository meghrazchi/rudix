"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import { getUsageAdoptionCharts } from "@/lib/api/usage-adoption";
import type {
  ActivationFunnelStep,
  UsageAdoptionQuery,
} from "@/lib/schemas/usage-adoption";

/** Step names as bars that shrink with the people who got that far. */
function Funnel({
  steps,
  empty,
}: {
  steps: readonly ActivationFunnelStep[];
  empty: string;
}) {
  const t = useTranslations("adminUsageAdoption");
  const figures = useFigures();
  const most = Math.max(0, ...steps.map((step) => step.users_reached));
  if (most === 0) return <p className="text-app-ink-muted text-sm">{empty}</p>;
  const worst = steps.reduce<ActivationFunnelStep | null>(
    (found, step) =>
      step.drop_off_rate !== null &&
      step.drop_off_rate > (found?.drop_off_rate ?? 0)
        ? step
        : found,
    null,
  );
  return (
    <ol className="space-y-3">
      {steps.map((step) => (
        <li
          key={step.step}
          data-testid={`funnel-${step.step}`}
          className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[14rem_1fr_9rem] sm:items-center"
        >
          <span className="text-app-ink font-medium">
            {t.has(`steps.${step.step}`) ? t(`steps.${step.step}`) : step.label}
          </span>
          <span
            aria-hidden="true"
            className="bg-app-muted order-last block h-2 overflow-hidden rounded sm:order-none"
          >
            <span
              className="bg-app-accent block h-full rounded"
              style={{ width: `${(step.users_reached / most) * 100}%` }}
            />
          </span>
          <span className="text-app-ink-muted tabular-nums sm:text-end">
            {t("peopleCount", { count: step.users_reached })}
            {(step.drop_off_rate ?? 0) > 0 ? (
              <span
                className={step === worst ? "text-app-danger ms-2" : "ms-2"}
              >
                -{figures.percent(step.drop_off_rate as number)}
              </span>
            ) : null}
          </span>
        </li>
      ))}
    </ol>
  );
}

/**
 * Where people get stuck. It counts everybody in the organization: a period
 * would leave out all who joined earlier.
 */
export function AdoptionSteps({ role }: { role: string | null }) {
  const t = useTranslations("adminUsageAdoption");
  const query: UsageAdoptionQuery = role ? { role } : {};
  const charts = useQuery({
    queryKey: queryKeys.admin.usageAdoptionCharts(query),
    queryFn: () => getUsageAdoptionCharts(query),
  });
  return (
    <SectionState
      isLoading={charts.isPending}
      error={charts.error}
      onRetry={() => void charts.refetch()}
    >
      {charts.data ? (
        <div className="space-y-10">
          <Section
            title={t("charts.activationFunnel")}
            description={t("charts.activationHint")}
          >
            <Funnel steps={charts.data.funnel} empty={t("charts.empty")} />
          </Section>
          <Section
            title={t("accountFunnel.title")}
            description={t("accountFunnel.description")}
          >
            <Funnel
              steps={charts.data.account_funnel}
              empty={t("accountFunnel.empty")}
            />
          </Section>
        </div>
      ) : null}
    </SectionState>
  );
}
