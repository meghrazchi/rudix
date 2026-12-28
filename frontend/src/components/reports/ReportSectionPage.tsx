"use client";

import type { ComponentType } from "react";
import { useTranslations } from "next-intl";

import { AccessReport } from "@/components/reports/AccessReport";
import { FeedbackReport } from "@/components/reports/FeedbackReport";
import { GapsReport } from "@/components/reports/GapsReport";
import { OverviewReport } from "@/components/reports/OverviewReport";
import { PersonalReports } from "@/components/reports/PersonalReports";
import { QualityReport } from "@/components/reports/QualityReport";
import { SourcesReport } from "@/components/reports/SourcesReport";
import { UsageReport } from "@/components/reports/UsageReport";
import { EmptyState } from "@/components/states/EmptyState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { canViewAdminUsage } from "@/lib/dashboard";
import {
  canViewReportSection,
  findReportSection,
  type ReportSectionId,
} from "@/lib/reports";
import { useAuthSession } from "@/lib/use-auth-session";

const REPORTS: Record<ReportSectionId, ComponentType> = {
  overview: OverviewReport,
  "answer-quality": QualityReport,
  "source-health": SourcesReport,
  "usage-adoption": UsageReport,
  "permissions-access": AccessReport,
  "feedback-issues": FeedbackReport,
  "knowledge-gaps": GapsReport,
};

/** One report, or why there is none. */
export function ReportSectionPage({ slug }: { slug?: string }) {
  const t = useTranslations("reports.states");
  const { state } = useAuthSession();
  const section = findReportSection(slug);
  if (state.status === "loading") return <SkeletonBlock rows={5} />;
  if (!section) {
    return (
      <EmptyState
        title={t("notFound")}
        description={t("notFoundDescription")}
      />
    );
  }
  const role = state.session?.role;
  if (!role || !canViewReportSection(role, section)) {
    return (
      <ForbiddenState
        title={t("unavailable")}
        description={t("unavailableDescription")}
        backHref="/reports"
        backLabel={t("back")}
      />
    );
  }
  if (section.id === "overview" && !canViewAdminUsage(role)) {
    return <PersonalReports role={role} />;
  }
  const Report = REPORTS[section.id];
  return <Report />;
}
