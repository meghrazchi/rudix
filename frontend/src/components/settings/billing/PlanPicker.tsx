"use client";

import { useTranslations } from "next-intl";
import {
  type BillingCatalogPlan,
  type BillingInterval,
} from "@/lib/api/billing";
import { formatMinorAmount } from "@/components/settings/billing/paymentFormat";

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

const INTERVALS: BillingInterval[] = ["month", "year"];

/** Plan cards with an interval switch; actions only for billing:manage. */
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

  if (plans.length === 0) {
    return <p className="text-sm text-[#777587]">{t("noPlans")}</p>;
  }

  return (
    <div className="space-y-4">
      <div
        role="radiogroup"
        aria-label={t("intervalLabel")}
        className="inline-flex rounded-xl border border-[#d2cee6] bg-white p-1"
      >
        {INTERVALS.map((value) => (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={interval === value}
            onClick={() => onIntervalChange(value)}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
              interval === value
                ? "bg-[#3525cd] text-white"
                : "text-[#464555] hover:bg-[#f5f3ff]"
            }`}
          >
            {value === "month" ? t("monthly") : t("yearly")}
          </button>
        ))}
      </div>

      <ul className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {plans.map((plan) => {
          const price = plan.prices.find((p) => p.interval === interval);
          const purchasable = plan.purchasable_intervals.includes(interval);
          const isCurrent =
            plan.plan_key === currentPlanKey && interval === currentInterval;
          const busy = busyPlanKey === plan.plan_key;
          return (
            <li
              key={plan.plan_key}
              className={`flex flex-col rounded-2xl border p-5 ${
                isCurrent
                  ? "border-[#3525cd] bg-[#f5f3ff]"
                  : "border-[#c7c4d8] bg-white"
              }`}
              data-testid={`plan-card-${plan.plan_key}`}
            >
              <h3 className="text-lg font-bold text-[#1b1b24]">
                {plan.display_name}
              </h3>
              <p className="mt-1 text-sm text-[#464555]">
                {price
                  ? t(interval === "month" ? "perMonth" : "perYear", {
                      price: formatMinorAmount(
                        price.amount_minor,
                        price.currency,
                      ),
                    })
                  : t("priceUnavailable")}
              </p>
              <div className="mt-4 flex-1" />
              {isCurrent ? (
                <span className="rounded-xl border border-[#3525cd] px-4 py-2 text-center text-sm font-semibold text-[#3525cd]">
                  {t("currentPlan")}
                </span>
              ) : canManage && purchasable ? (
                <button
                  type="button"
                  disabled={busyPlanKey !== null}
                  onClick={() => onSelect(plan)}
                  className="rounded-xl bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-[#2b1fa8] disabled:opacity-60"
                >
                  {busy
                    ? t("redirecting")
                    : hasSubscription
                      ? t("switchTo", { plan: plan.display_name })
                      : t("subscribe")}
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>
      {!canManage && (
        <p className="text-xs text-[#777587]">{t("manageOnlyHint")}</p>
      )}
    </div>
  );
}
