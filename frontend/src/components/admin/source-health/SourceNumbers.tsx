"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { NumberRows } from "@/components/admin/kit/NumberRows";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { useSourceWords } from "@/components/admin/source-health/sourceHealthWords";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import {
  getSourceHealthCharts,
  getSourceHealthSummary,
} from "@/lib/api/source-health";
import type { SourceHealthSummary } from "@/lib/schemas/source-health";

/** Numbers that ask for a look as soon as they are above zero. */
const TO_CHECK = [
  ["failedIndexing", "failed_indexing"],
  ["expired", "expired"],
  ["stale", "stale"],
  ["needsReview", "needs_review"],
  ["ocrLowConfidence", "ocr_low_confidence"],
  ["tableExtractionWarnings", "table_extraction_warnings"],
  ["missingMetadata", "missing_metadata"],
] as const satisfies readonly (readonly [string, keyof SourceHealthSummary])[];

const OTHER = [
  ["totalSources", "total_sources"],
  ["indexed", "indexed"],
  ["pending", "pending"],
  ["ocrRequired", "ocr_required"],
  ["unreviewed", "unreviewed"],
  ["deprecated", "deprecated"],
] as const satisfies readonly (readonly [string, keyof SourceHealthSummary])[];

/** What needs a look, and every number on demand. */
export function SourceNumbers() {
  const t = useTranslations("adminSourceHealth");
  const word = useSourceWords();
  const summaryQuery = useQuery({
    queryKey: queryKeys.admin.sourceHealthSummary,
    queryFn: getSourceHealthSummary,
  });
  const chartsQuery = useQuery({
    queryKey: queryKeys.admin.sourceHealthCharts,
    queryFn: getSourceHealthCharts,
  });
  const summary = summaryQuery.data;
  const charts = chartsQuery.data;
  const findings = summary
    ? TO_CHECK.filter(([, field]) => summary[field] > 0)
    : [];
  const list = (
    title: string,
    rows: readonly (readonly [string, string])[],
  ) => <NumberRows title={t(title)} rows={rows} empty={t("charts.empty")} />;
  return (
    <SectionState
      isLoading={summaryQuery.isLoading}
      error={summaryQuery.error}
      onRetry={() => void summaryQuery.refetch()}
    >
      {summary ? (
        <div className="space-y-4">
          {findings.length === 0 ? (
            <p className="text-app-ink-muted text-sm">{t("allGood")}</p>
          ) : (
            <ul
              aria-label={t("toCheck")}
              className="flex flex-wrap gap-x-8 gap-y-2 text-sm"
            >
              {findings.map(([key, field]) => (
                <li key={key}>
                  <StateText
                    tone={key === "failedIndexing" ? "danger" : "warning"}
                    label={`${t(`metrics.${key}`)}: ${summary[field]}`}
                  />
                </li>
              ))}
            </ul>
          )}
          <Disclosure label={t("allNumbers")}>
            <div className="space-y-8">
              <Facts
                columns={3}
                items={[...OTHER, ...TO_CHECK].map(([key, field]) => ({
                  label: t(`metrics.${key}`),
                  value: summary[field],
                }))}
              />
              <SectionState
                isLoading={chartsQuery.isLoading}
                error={chartsQuery.error}
                onRetry={() => void chartsQuery.refetch()}
              >
                {charts ? (
                  <div className="grid gap-x-12 gap-y-8 md:grid-cols-2">
                    {list(
                      "charts.statusDistribution",
                      charts.status_distribution.map((row) => [
                        word("statuses", row.status),
                        String(row.count),
                      ]),
                    )}
                    {list(
                      "charts.ocrQuality",
                      charts.ocr_quality_distribution.map((row) => [
                        word("ocr", row.ocr_quality_status),
                        String(row.count),
                      ]),
                    )}
                    {list(
                      "charts.staleByCollection",
                      charts.stale_by_collection.map((row) => [
                        row.collection_name,
                        String(row.stale_count),
                      ]),
                    )}
                    {list(
                      "charts.reviewNeedsByOwner",
                      charts.review_needs_by_owner.map((row) => [
                        row.owner_name,
                        String(row.needs_review_count),
                      ]),
                    )}
                    {list(
                      "charts.connectorFreshness",
                      charts.connector_freshness.map((row) => [
                        row.connector_name,
                        row.days_since_last_sync === null
                          ? t("charts.neverSynced")
                          : t("charts.daysAgo", {
                              count: row.days_since_last_sync,
                            }),
                      ]),
                    )}
                    {list(
                      "charts.indexingFailures",
                      charts.indexing_failures
                        .filter((row) => row.failed_count > 0)
                        .map((row) => [row.date, String(row.failed_count)]),
                    )}
                  </div>
                ) : null}
              </SectionState>
            </div>
          </Disclosure>
        </div>
      ) : null}
    </SectionState>
  );
}
