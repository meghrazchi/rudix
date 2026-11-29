"use client";

import { AlertTriangle, CalendarClock } from "lucide-react";
import { useTranslations } from "next-intl";
import { type BillingSubscriptionInfo } from "@/lib/api/billing";
import { formatDate } from "@/components/settings/billing/billingShared";

/** Past-due (with the grace end) and cancel-at-period-end notices. */
export function SubscriptionStatusBanner({
  subscription,
  canManage,
  onResume,
  resuming,
}: {
  subscription: BillingSubscriptionInfo;
  canManage: boolean;
  onResume: () => void;
  resuming: boolean;
}) {
  const t = useTranslations("settings.billing.payments.banner");

  if (subscription.status === "past_due" || subscription.status === "unpaid") {
    return (
      <div
        role="alert"
        className="flex items-start gap-3 rounded-2xl border border-amber-300 bg-amber-50 p-4"
        data-testid="billing-past-due-banner"
      >
        <AlertTriangle
          size={20}
          className="mt-0.5 shrink-0 text-amber-700"
          aria-hidden="true"
        />
        <div>
          <p className="text-sm font-semibold text-amber-900">
            {t("pastDueTitle")}
          </p>
          <p className="text-sm text-amber-900">
            {subscription.grace_until
              ? t("pastDueBody", { date: formatDate(subscription.grace_until) })
              : t("pastDueNoDate")}
          </p>
        </div>
      </div>
    );
  }

  if (subscription.cancel_at_period_end) {
    return (
      <div
        role="status"
        className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#d2cee6] bg-[#f5f3ff] p-4"
        data-testid="billing-canceling-banner"
      >
        <div className="flex items-start gap-3">
          <CalendarClock
            size={20}
            className="mt-0.5 shrink-0 text-[#3525cd]"
            aria-hidden="true"
          />
          <div>
            <p className="text-sm font-semibold text-[#1b1b24]">
              {t("cancelingTitle", {
                date: formatDate(subscription.current_period_end),
              })}
            </p>
            <p className="text-sm text-[#5c5871]">{t("cancelingBody")}</p>
          </div>
        </div>
        {canManage && (
          <button
            type="button"
            onClick={onResume}
            disabled={resuming}
            className="rounded-xl border border-[#d2cee6] bg-white px-4 py-2 text-sm font-semibold text-[#3525cd] transition-colors hover:bg-[#f5f3ff] disabled:opacity-60"
          >
            {resuming ? t("resuming") : t("resume")}
          </button>
        )}
      </div>
    );
  }

  return null;
}
