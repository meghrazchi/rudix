"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";

import type { SupportedLocale } from "@/i18n/routing";
import { getBillingCapabilities, getBillingPlanInfo } from "@/lib/api/billing";
import { formatDate } from "@/lib/i18n-format";
import { usePermissions } from "@/lib/use-permissions";

/** One line about a plan that needs a decision; nothing when all is well. */
export function BillingNotice() {
  const t = useTranslations("dashboard.billing");
  const locale = useLocale() as SupportedLocale;
  const { hasAnyPermission } = usePermissions();
  const plan = useQuery({
    queryKey: ["billing", "dashboard", "plan"],
    queryFn: getBillingPlanInfo,
    enabled:
      hasAnyPermission("billing:view", "billing:manage") &&
      getBillingCapabilities().planEnabled,
    retry: false,
  }).data;
  if (!plan) return null;

  const notices: Partial<Record<typeof plan.status, [string, string]>> = {
    trialing: [
      t("trialing"),
      plan.trial_end_date
        ? t("trialingDescription", {
            date: formatDate(plan.trial_end_date, locale),
          })
        : t("trialingDescriptionAlt"),
    ],
    past_due: [t("pastDue"), t("pastDueDescription")],
    cancelled: [t("cancelled"), t("cancelledDescription")],
  };
  const notice = notices[plan.status];
  if (!notice) return null;
  return (
    <aside className="border-app-border flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border px-4 py-3 text-sm">
      <TriangleAlert
        aria-hidden="true"
        className="text-app-warning h-4 w-4 shrink-0"
      />
      <p className="text-app-ink font-medium">{notice[0]}</p>
      <p className="text-app-ink-muted">{notice[1]}</p>
      <Link
        href="/admin/organization/billing"
        className="app-focus text-app-accent rounded font-medium hover:underline sm:ms-auto"
      >
        {t("openBilling")}
      </Link>
    </aside>
  );
}
