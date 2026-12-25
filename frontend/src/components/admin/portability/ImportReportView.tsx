"use client";

import { useTranslations } from "next-intl";

import { Notice, type NoticeTone } from "@/components/admin/kit/Notice";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { formatDateTime } from "@/components/admin/portability/download";
import type {
  ImportReport,
  ImportReportIssue,
} from "@/lib/schemas/org-portability";

function IssueList({
  issues,
  tone,
  title,
}: {
  issues: ImportReportIssue[];
  tone: NoticeTone;
  title: string;
}) {
  if (issues.length === 0) return null;
  return (
    <Notice tone={tone}>
      <h3 className="font-medium">{title}</h3>
      <ul className="mt-2 space-y-1">
        {issues.map((issue, index) => (
          <li key={`${issue.code}-${issue.table ?? ""}-${index}`}>
            {issue.message}
            {issue.count !== null ? ` (${issue.count})` : ""}{" "}
            <code dir="ltr" className="text-app-ink-subtle text-[13px]">
              {issue.code}
            </code>
          </li>
        ))}
      </ul>
    </Notice>
  );
}

/** The owner view of the validation report: counts, issues with codes, decisions. */
export function ImportReportView({ report }: { report: ImportReport }) {
  const t = useTranslations("adminPortability.full.import.report");
  const plan = report.plan;
  const unknown = t("unknown");
  return (
    <div className="space-y-4">
      <Notice tone={report.ok ? "success" : "danger"}>
        {report.ok ? t("ok") : t("failed")}
      </Notice>
      <Facts
        columns={3}
        items={[
          {
            label: t("formatVersion"),
            value: report.archive.format_version ?? unknown,
          },
          {
            label: t("exportedAt"),
            value: formatDateTime(report.archive.exported_at, unknown),
          },
          { label: t("totalRows"), value: report.archive.total_rows },
          {
            label: t("partial"),
            value: report.archive.partial ? t("yes") : t("no"),
          },
          ...(plan
            ? [
                { label: t("idMode"), value: t(`idModes.${plan.id_mode}`) },
                {
                  label: t("embedding"),
                  value: `${t(`embeddingDecisions.${plan.embedding.decision}`)}${
                    plan.embedding.reason ? ` - ${plan.embedding.reason}` : ""
                  }`,
                },
                {
                  label: t("identities"),
                  value: t("identityCounts", {
                    total: plan.identity.users_in_archive,
                    matched: plan.identity.matched,
                    created: plan.identity.to_create,
                  }),
                },
                {
                  label: t("organization"),
                  value: plan.organization.name ?? unknown,
                },
              ]
            : []),
        ]}
      />

      {plan?.organization.slug_conflict ? (
        <Notice tone="warning">
          {plan.organization.suggested_slug
            ? t("slugConflictSuggested", {
                slug: plan.organization.slug ?? "",
                suggested: plan.organization.suggested_slug,
              })
            : t("slugConflict", { slug: plan.organization.slug ?? "" })}
        </Notice>
      ) : null}

      <IssueList issues={report.errors} tone="danger" title={t("errors")} />
      <IssueList
        issues={report.warnings}
        tone="warning"
        title={t("warnings")}
      />
      <IssueList issues={report.infos} tone="info" title={t("infos")} />

      {plan && plan.follow_ups.length > 0 ? (
        <div>
          <h3 className="text-app-ink text-sm font-medium">{t("followUps")}</h3>
          <ul className="text-app-ink-muted mt-2 list-disc space-y-1 ps-5 text-sm">
            {plan.follow_ups.map((item) => (
              <li key={item.code}>
                {item.message}
                {item.count !== null ? ` (${item.count})` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {plan && plan.tables.length > 0 ? (
        <div className="border-app-border border-b">
          <Disclosure label={t("tables", { count: plan.tables.length })}>
            <table className="w-full text-sm">
              <thead className="text-app-ink-subtle text-start text-[13px]">
                <tr>
                  <th className="py-1 pe-3 text-start">{t("table")}</th>
                  <th className="py-1 pe-3 text-start">{t("rowsInArchive")}</th>
                  <th className="py-1 text-start">{t("toCreate")}</th>
                </tr>
              </thead>
              <tbody>
                {plan.tables.map((row) => (
                  <tr key={row.table}>
                    <td className="py-1 pe-3 font-mono text-[13px]">
                      {row.table}
                    </td>
                    <td className="py-1 pe-3">{row.rows_in_archive}</td>
                    <td className="py-1">{row.to_create}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Disclosure>
        </div>
      ) : null}
    </div>
  );
}
