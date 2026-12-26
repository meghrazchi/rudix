"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import { MFA_STATUS_QUERY_KEY, getMfaStatus } from "@/lib/api/mfa";

/**
 * Grace-period reminder (0.9.0, R09-02): the active organisation requires
 * MFA and the user has no factor yet. Rendered by ProtectedAppLayout.
 */
export default function MfaEnrolmentBanner() {
  const t = useTranslations("authMfa.banner");
  const format = useFormatter();
  const { data } = useQuery({
    queryKey: MFA_STATUS_QUERY_KEY,
    queryFn: getMfaStatus,
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
  if (
    !data ||
    !data.enabled ||
    data.enrolled ||
    !data.organization_mfa_required ||
    !data.enrolment_due_at
  ) {
    return null;
  }
  const date = format.dateTime(new Date(data.enrolment_due_at), {
    dateStyle: "medium",
  });
  return (
    <div
      role="status"
      data-testid="mfa-enrolment-banner"
      className="border-app-warning bg-app-warning-soft text-app-warning mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3 text-sm"
    >
      <div>
        <p className="font-semibold">{t("title")}</p>
        <p>{t("description", { date })}</p>
      </div>
      <Link
        href="/settings?tab=security"
        className="border-app-warning rounded-lg border px-3 py-1.5 font-semibold"
      >
        {t("action")}
      </Link>
    </div>
  );
}
