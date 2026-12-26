"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/kit/Section";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import { getSourceHealthError } from "@/lib/api/source-health";
import type { SourceHealthRow } from "@/lib/schemas/source-health";

/** What went wrong with one source. */
export function SourceProblemDrawer({
  row,
  onClose,
}: {
  row: SourceHealthRow;
  onClose: () => void;
}) {
  const t = useTranslations("adminSourceHealth");
  const query = useQuery({
    queryKey: queryKeys.admin.sourceHealthError(row.source_type, row.source_id),
    queryFn: () => getSourceHealthError(row.source_type, row.source_id),
  });
  const detail = query.data;
  const warnings = detail?.extraction_warnings ?? [];
  const tables = detail?.table_warnings ?? [];
  return (
    <Drawer
      open
      onClose={onClose}
      title={t("drawer.errorTitle")}
      description={row.source_name}
    >
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={
          !detail?.error_message && warnings.length + tables.length === 0
        }
        emptyTitle={t("drawer.noIssues")}
      >
        <div className="space-y-6">
          {detail?.error_message ? (
            <Section title={t("drawer.errorMessage")}>
              <pre
                dir="ltr"
                className="border-app-border text-app-ink max-h-48 overflow-auto rounded-lg border p-3 text-[13px] whitespace-pre-wrap"
              >
                {detail.error_message}
              </pre>
            </Section>
          ) : null}
          {warnings.length > 0 ? (
            <Section title={t("drawer.extractionWarnings")}>
              <ul className="text-app-ink list-disc space-y-1 ps-5 text-sm">
                {warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            </Section>
          ) : null}
          {tables.length > 0 ? (
            <Section title={t("drawer.tableWarnings")}>
              <ul className="text-app-ink list-disc space-y-1 ps-5 text-sm">
                {tables.map((warning) => (
                  <li key={warning.chunk_id}>
                    {t("drawer.tableWarningLine", {
                      page: warning.page_number ?? "-",
                      confidence:
                        warning.confidence === null
                          ? "-"
                          : Math.round(warning.confidence * 100),
                    })}
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
        </div>
      </SectionState>
    </Drawer>
  );
}
