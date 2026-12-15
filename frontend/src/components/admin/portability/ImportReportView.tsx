"use client";

import { useTranslations } from "next-intl";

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
  tone: "rose" | "amber" | "slate";
  title: string;
}) {
  if (issues.length === 0) return null;
  const color = {
    rose: "border-rose-200 bg-rose-50 text-rose-900",
    amber: "border-amber-200 bg-amber-50 text-amber-900",
    slate: "border-slate-200 bg-slate-50 text-slate-800",
  }[tone];
  return (
    <div className={`rounded-lg border px-4 py-3 ${color}`}>
      <h4 className="text-sm font-semibold">{title}</h4>
      <ul className="mt-2 space-y-1 text-sm">
        {issues.map((issue, index) => (
          <li key={`${issue.code}-${issue.table ?? ""}-${index}`}>
            <code className="rounded bg-white/70 px-1 text-xs">
              {issue.code}
            </code>{" "}
            {issue.message}
            {issue.count !== null ? ` (${issue.count})` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
        {label}
      </dt>
      <dd className="mt-0.5 text-sm text-slate-900">{value}</dd>
    </div>
  );
}

/** The owner view of the validation report: counts, issues with codes, decisions. */
export function ImportReportView({ report }: { report: ImportReport }) {
  const t = useTranslations("adminPortability.full.import.report");
  const plan = report.plan;
  const unknown = t("unknown");
  return (
    <div className="space-y-4">
      <p
        className={`rounded-lg px-3 py-2 text-sm font-semibold ${
          report.ok
            ? "bg-emerald-50 text-emerald-800"
            : "bg-rose-50 text-rose-800"
        }`}
      >
        {report.ok ? t("ok") : t("failed")}
      </p>

      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Fact
          label={t("formatVersion")}
          value={report.archive.format_version ?? unknown}
        />
        <Fact
          label={t("exportedAt")}
          value={formatDateTime(report.archive.exported_at, unknown)}
        />
        <Fact
          label={t("totalRows")}
          value={String(report.archive.total_rows)}
        />
        <Fact
          label={t("partial")}
          value={report.archive.partial ? t("yes") : t("no")}
        />
        {plan ? (
          <>
            <Fact label={t("idMode")} value={t(`idModes.${plan.id_mode}`)} />
            <Fact
              label={t("embedding")}
              value={`${t(`embeddingDecisions.${plan.embedding.decision}`)}${
                plan.embedding.reason ? ` - ${plan.embedding.reason}` : ""
              }`}
            />
            <Fact
              label={t("identities")}
              value={t("identityCounts", {
                total: plan.identity.users_in_archive,
                matched: plan.identity.matched,
                created: plan.identity.to_create,
              })}
            />
            <Fact
              label={t("organization")}
              value={plan.organization.name ?? unknown}
            />
          </>
        ) : null}
      </dl>

      {plan?.organization.slug_conflict ? (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {plan.organization.suggested_slug
            ? t("slugConflictSuggested", {
                slug: plan.organization.slug ?? "",
                suggested: plan.organization.suggested_slug,
              })
            : t("slugConflict", { slug: plan.organization.slug ?? "" })}
        </p>
      ) : null}

      <IssueList issues={report.errors} tone="rose" title={t("errors")} />
      <IssueList issues={report.warnings} tone="amber" title={t("warnings")} />
      <IssueList issues={report.infos} tone="slate" title={t("infos")} />

      {plan && plan.follow_ups.length > 0 ? (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-3">
          <h4 className="text-sm font-semibold text-indigo-900">
            {t("followUps")}
          </h4>
          <ul className="mt-2 list-disc space-y-1 ps-5 text-sm text-indigo-900">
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
        <details className="rounded-lg border border-slate-200 px-4 py-3">
          <summary className="cursor-pointer text-sm font-semibold text-slate-800">
            {t("tables", { count: plan.tables.length })}
          </summary>
          <table className="mt-3 min-w-full text-sm">
            <thead className="text-start text-xs text-slate-500 uppercase">
              <tr>
                <th className="py-1 pe-3 text-start">{t("table")}</th>
                <th className="py-1 pe-3 text-start">{t("rowsInArchive")}</th>
                <th className="py-1 text-start">{t("toCreate")}</th>
              </tr>
            </thead>
            <tbody>
              {plan.tables.map((row) => (
                <tr key={row.table}>
                  <td className="py-1 pe-3 font-mono text-xs">{row.table}</td>
                  <td className="py-1 pe-3">{row.rows_in_archive}</td>
                  <td className="py-1">{row.to_create}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ) : null}
    </div>
  );
}
