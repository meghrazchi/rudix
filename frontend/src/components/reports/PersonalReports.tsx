"use client";

import { useTranslations } from "next-intl";

import { ReportLink } from "@/components/reports/ReportLink";
import type { AppRole } from "@/lib/auth-session";
import { getVisibleReportSections } from "@/lib/reports";

/** Entry for people who may not see figures of the whole organization. */
export function PersonalReports({ role }: { role: AppRole }) {
  const t = useTranslations("reports");
  const sections = getVisibleReportSections(role).filter(
    ({ id }) => id !== "overview",
  );
  return (
    <div className="space-y-6">
      <p className="text-app-ink max-w-prose text-base">
        {t("personal.hint")}{" "}
        <ReportLink href="/insights">{t("personal.own")}</ReportLink>
      </p>
      {sections.length > 0 ? (
        <ul className="divide-app-border border-app-border divide-y border-y">
          {sections.map(({ id, href }) => (
            <li key={id} className="py-4">
              <ReportLink href={href}>{t(`sections.${id}`)}</ReportLink>
              <p className="text-app-ink-muted mt-1 text-sm">
                {t(`purposes.${id}`)}
              </p>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
