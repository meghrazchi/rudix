import type { AppRole } from "@/lib/auth-session";

export type ReportSectionId =
  | "overview"
  | "answer-quality"
  | "source-health"
  | "usage-adoption"
  | "permissions-access"
  | "feedback-issues"
  | "knowledge-gaps";

export type ReportSection = {
  id: ReportSectionId;
  href: string;
  allowedRoles: readonly AppRole[];
};

const PERSONAL_ROLES: readonly AppRole[] = [
  "member",
  "viewer",
  "reviewer",
  "admin",
  "owner",
];
const REVIEW_ROLES: readonly AppRole[] = ["reviewer", "admin", "owner"];
const ADMIN_ROLES: readonly AppRole[] = ["admin", "owner"];

/** Each report for the roles whose data the backend serves. */
export const REPORT_SECTIONS: readonly ReportSection[] = [
  {
    id: "overview",
    href: "/reports",
    allowedRoles: PERSONAL_ROLES,
  },
  {
    id: "answer-quality",
    href: "/reports/answer-quality",
    allowedRoles: REVIEW_ROLES,
  },
  {
    id: "source-health",
    href: "/reports/source-health",
    allowedRoles: ADMIN_ROLES,
  },
  {
    id: "usage-adoption",
    href: "/reports/usage-adoption",
    allowedRoles: ADMIN_ROLES,
  },
  {
    id: "permissions-access",
    href: "/reports/permissions-access",
    allowedRoles: ADMIN_ROLES,
  },
  {
    id: "feedback-issues",
    href: "/reports/feedback-issues",
    allowedRoles: REVIEW_ROLES,
  },
  {
    id: "knowledge-gaps",
    href: "/reports/knowledge-gaps",
    allowedRoles: ADMIN_ROLES,
  },
];

export function getVisibleReportSections(role: AppRole): ReportSection[] {
  return REPORT_SECTIONS.filter((section) =>
    section.allowedRoles.includes(role),
  );
}

export function findReportSection(slug?: string): ReportSection | null {
  const id = slug || "overview";
  return REPORT_SECTIONS.find((section) => section.id === id) ?? null;
}

export function canViewReportSection(
  role: AppRole,
  section: ReportSection,
): boolean {
  return section.allowedRoles.includes(role);
}
