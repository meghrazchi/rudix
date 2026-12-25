"use client";

import { formatDate } from "@/components/documents/detail/detail-format";
import type { DocumentDetailController } from "@/components/documents/detail/useDocumentDetail";
import { StatusText } from "@/components/documents/StatusText";

/** Errors tab: severity summary, error log table, and recommendations. */
export function DocumentErrorsTab({ ctl }: { ctl: DocumentDetailController }) {
  const { td, errorRows, errorSummary, recommendations } = ctl;
  return (
    <section className="space-y-4">
      <dl className="flex gap-10 text-sm">
        <div>
          <dt className="text-app-ink-subtle">{td("criticalErrors")}</dt>
          <dd className="text-app-ink mt-0.5">{errorSummary.critical}</dd>
        </div>
        <div>
          <dt className="text-app-ink-subtle">{td("warningsLabel")}</dt>
          <dd className="text-app-ink mt-0.5">{errorSummary.warnings}</dd>
        </div>
      </dl>

      <div className="border-app-border overflow-hidden rounded-lg border">
        <div className="border-app-border bg-app-surface text-app-ink border-b px-3 py-2 text-sm font-semibold">
          {td("errorLog")}
        </div>
        {errorRows.length === 0 ? (
          <p className="text-app-ink-muted px-3 py-4 text-sm">
            {td("noErrors")}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-start text-sm">
              <thead className="bg-app-surface text-app-ink-muted text-xs">
                <tr>
                  <th className="px-3 py-2 font-semibold">
                    {td("errorColType")}
                  </th>
                  <th className="px-3 py-2 font-semibold">
                    {td("errorColSeverity")}
                  </th>
                  <th className="px-3 py-2 font-semibold">
                    {td("errorColMessage")}
                  </th>
                  <th className="px-3 py-2 font-semibold">
                    {td("errorColTimestamp")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {errorRows.map((row) => (
                  <tr key={row.key} className="border-app-border border-t">
                    <td className="text-app-ink px-3 py-3">{row.type}</td>
                    <td className="px-3 py-3">
                      <StatusText
                        label={row.severity}
                        tone={
                          row.severity === "critical" ? "danger" : "warning"
                        }
                      />
                    </td>
                    <td className="text-app-ink px-3 py-3">
                      {row.message}
                      {row.code ? (
                        <span className="text-app-ink-muted ms-1 font-mono text-xs">
                          ({row.code})
                        </span>
                      ) : null}
                    </td>
                    <td className="text-app-ink-muted px-3 py-3 font-mono text-xs">
                      {formatDate(row.timestamp)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="border-app-border border-t pt-5">
        <p className="text-app-ink mb-2 text-sm font-semibold">
          {td("recommendations")}
        </p>
        <ul className="text-app-ink list-disc space-y-1 ps-4 text-sm">
          {recommendations.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </section>
  );
}
