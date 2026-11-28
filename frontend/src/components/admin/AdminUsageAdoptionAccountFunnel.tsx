"use client";

import { useTranslations } from "next-intl";

import { HorizontalBarChart } from "@/components/admin/AdminBarChartsLazy";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import type { ActivationFunnelStep } from "@/lib/schemas/usage-adoption";

const KNOWN_STEPS = new Set([
  "invited",
  "accepted_invitation",
  "verified_email",
  "first_login",
]);

type AccountFunnelProps = {
  steps: ActivationFunnelStep[] | undefined;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
};

/**
 * Account funnel (invited -> accepted -> verified -> first sign-in) from the
 * `account_funnel` field of the usage-adoption charts. Uses the same bar chart
 * as the other cards on the page and a text list so the numbers are readable
 * without the chart.
 */
export function AdminUsageAdoptionAccountFunnel({
  steps,
  isLoading,
  error,
  onRetry,
}: AccountFunnelProps) {
  const t = useTranslations("adminUsageAdoption");

  function stepLabel(step: ActivationFunnelStep): string {
    return KNOWN_STEPS.has(step.step)
      ? t(`accountFunnel.steps.${step.step}`)
      : step.label;
  }

  const hasData = (steps ?? []).some((step) => step.users_reached > 0);

  return (
    <section
      aria-labelledby="account-funnel-title"
      className="rounded-2xl border border-[#d7d4e8] bg-white p-4 shadow-sm"
    >
      <h3
        id="account-funnel-title"
        className="text-sm font-bold text-[#2a2640]"
      >
        {t("accountFunnel.title")}
      </h3>
      <p className="mt-1 mb-3 text-xs text-[#5f5b72]">
        {t("accountFunnel.description")}
      </p>
      {isLoading ? (
        <LoadingState compact title={t("accountFunnel.loading")} />
      ) : error ? (
        <ErrorState
          compact
          title={t("accountFunnel.errorTitle")}
          error={error}
          onRetry={onRetry}
        />
      ) : !steps || !hasData ? (
        <p className="py-6 text-center text-xs text-[#8d8aa3]">
          {t("accountFunnel.empty")}
        </p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          <HorizontalBarChart
            data={steps.map((step) => ({
              label: stepLabel(step),
              value: step.users_reached,
            }))}
            labelWidth={150}
          />
          <ol className="space-y-2 text-sm text-[#2f2a46]">
            {steps.map((step) => (
              <li
                key={step.step}
                className="flex items-baseline justify-between gap-3"
                data-testid={`account-funnel-${step.step}`}
              >
                <span>{stepLabel(step)}</span>
                <span className="text-right">
                  <strong>{step.users_reached}</strong>
                  {step.drop_off_rate !== null ? (
                    <span className="ml-2 text-xs text-[#8d8aa3]">
                      {t("accountFunnel.dropOff", {
                        percent: Math.round(step.drop_off_rate * 100),
                      })}
                    </span>
                  ) : null}
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}
