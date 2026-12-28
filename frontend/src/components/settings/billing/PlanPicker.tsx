"use client";

import clsx from "clsx";
import { useLocale, useTranslations } from "next-intl";

import { formatMinorAmount } from "@/components/settings/billing/paymentFormat";
import { Button } from "@/components/ui/Button";
import type { BillingCatalogPlan, BillingInterval } from "@/lib/api/billing";

export type PlanPickerProps = {
  plans: BillingCatalogPlan[];
  interval: BillingInterval;
  onIntervalChange: (interval: BillingInterval) => void;
  currentPlanKey: string | null;
  currentInterval: BillingInterval | null;
  hasSubscription: boolean;
  canManage: boolean;
  busyPlanKey: string | null;
  onSelect: (plan: BillingCatalogPlan) => void;
};

const INTERVALS = [
  ["month", "monthly"],
  ["year", "yearly"],
] as const;

/** Plans side by side with a month/year switch; actions only for billing:manage. */
export function PlanPicker({
  plans,
  interval,
  onIntervalChange,
  currentPlanKey,
  currentInterval,
  hasSubscription,
  canManage,
  busyPlanKey,
  onSelect,
}: PlanPickerProps) {
  const t = useTranslations("settings.billing.payments");
  const locale = useLocale();
  if (plans.length === 0) {
    return <p className="text-app-ink-muted text-sm">{t("noPlans")}</p>;
  }
  return (
    <div className="space-y-4">
      <div
        role="radiogroup"
        aria-label={t("intervalLabel")}
        className="flex flex-wrap gap-x-5 gap-y-2"
      >
        {INTERVALS.map(([value, label]) => (
          <label
            key={value}
            className="text-app-ink flex cursor-pointer items-center gap-2 text-sm"
          >
            <input
              type="radio"
              name="billing-interval"
              className="app-focus accent-app-accent h-4 w-4"
              checked={interval === value}
              onChange={() => onIntervalChange(value)}
            />
            {t(label)}
          </label>
        ))}
      </div>
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {plans.map((plan) => {
          const price = plan.prices.find((p) => p.interval === interval);
          const purchasable = plan.purchasable_intervals.includes(interval);
          const isCurrent =
            plan.plan_key === currentPlanKey && interval === currentInterval;
          return (
            <li
              key={plan.plan_key}
              data-testid={`plan-card-${plan.plan_key}`}
              className={clsx(
                "flex flex-col gap-4 rounded-lg border p-4",
                isCurrent ? "border-app-accent" : "border-app-border",
              )}
            >
              <div>
                <h3 className="text-app-ink text-base font-semibold">
                  {plan.display_name}
                </h3>
                <p className="text-app-ink-muted mt-1 text-sm">
                  {price
                    ? t(interval === "month" ? "perMonth" : "perYear", {
                        price: formatMinorAmount(
                          price.amount_minor,
                          price.currency,
                          locale,
                        ),
                      })
                    : t("priceUnavailable")}
                </p>
              </div>
              {isCurrent ? (
                <p className="text-app-accent mt-auto flex h-9 items-center text-sm font-medium">
                  {t("currentPlan")}
                </p>
              ) : canManage && purchasable ? (
                <Button
                  className="mt-auto self-start"
                  loading={busyPlanKey === plan.plan_key}
                  disabled={busyPlanKey !== null}
                  onClick={() => onSelect(plan)}
                >
                  {hasSubscription
                    ? t("switchTo", { plan: plan.display_name })
                    : t("subscribe")}
                </Button>
              ) : null}
            </li>
          );
        })}
      </ul>
      {canManage ? null : (
        <p className="text-app-ink-muted text-sm">{t("manageOnlyHint")}</p>
      )}
    </div>
  );
}
