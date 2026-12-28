"use client";

import { useLocale, useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import type { SupportedLocale } from "@/i18n/routing";
import type { BillingSubscriptionInfo } from "@/lib/api/billing";
import { formatDate } from "@/lib/i18n-format";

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
  const locale = useLocale() as SupportedLocale;
  if (subscription.status === "past_due" || subscription.status === "unpaid") {
    return (
      <div role="alert" data-testid="billing-past-due-banner">
        <p className="text-app-danger text-sm font-medium">
          {t("pastDueTitle")}
        </p>
        <p className="text-app-ink mt-1 text-sm">
          {subscription.grace_until
            ? t("pastDueBody", {
                date: formatDate(subscription.grace_until, locale),
              })
            : t("pastDueNoDate")}
        </p>
      </div>
    );
  }
  if (!subscription.cancel_at_period_end) return null;
  return (
    <div
      role="status"
      data-testid="billing-canceling-banner"
      className="flex flex-wrap items-center justify-between gap-3"
    >
      <div>
        <p className="text-app-ink text-sm font-medium">
          {subscription.current_period_end
            ? t("cancelingTitle", {
                date: formatDate(subscription.current_period_end, locale),
              })
            : t("cancelingTitleNoDate")}
        </p>
        <p className="text-app-ink-muted mt-1 text-sm">{t("cancelingBody")}</p>
      </div>
      {canManage ? (
        <Button loading={resuming} onClick={onResume}>
          {t("resume")}
        </Button>
      ) : null}
    </div>
  );
}
