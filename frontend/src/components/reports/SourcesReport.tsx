"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { ReportLink } from "@/components/reports/ReportLink";
import {
  useConnectors,
  useFailedJobs,
  useTrust,
} from "@/components/reports/report-queries";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";

const WARNINGS = {
  stale_source: "stale_source_count",
  ocr: "ocr_count",
  extraction: "extraction_count",
  processing: "processing_count",
  citation_validation_failed: "citation_validation_failed_count",
} as const;

/** Whether documents and connected sources are complete and up to date. */
export function SourcesReport() {
  const t = useTranslations("reports.sources");
  const trustText = useTranslations("answerQuality.trust");
  const figures = useFigures();
  const { data: trust, ...trustState } = useTrust();
  const { data: jobs, ...jobState } = useFailedJobs();
  const { data: connectors, ...connectorState } = useConnectors();
  const connected = connectors?.items ?? [];
  const working = connected.filter(
    (item) => item.status === "active" && !item.error_message,
  ).length;
  const warnings = trust
    ? Object.entries(WARNINGS)
        .map(([key, field]) => ({
          category: trustText(`warnings.${key}`),
          count: trust.warnings[field],
        }))
        .filter(({ count }) => count > 0)
        .sort((left, right) => right.count - left.count)
    : [];

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <FigureTile
          {...jobState}
          label={t("failed")}
          value={jobs ? figures.number(jobs.total) : null}
        />
        <FigureTile
          {...connectorState}
          label={t("connected")}
          value={
            connected.length
              ? t("working", { working, total: connected.length })
              : null
          }
          emptyHint={t("noConnected")}
          href="/admin/sources/connectors"
        />
        <FigureTile
          {...trustState}
          label={t("stale")}
          value={
            trust?.total_answers
              ? figures.number(trust.warnings.stale_source_count)
              : null
          }
          emptyHint={t("notRecorded")}
          href="/admin/sources/health"
        />
        <FigureTile
          {...trustState}
          label={t("citations")}
          value={
            trust?.total_answers
              ? figures.number(trust.warnings.citation_validation_failed_count)
              : null
          }
          emptyHint={t("notRecorded")}
        />
      </div>
      <ChartFrame
        kind="bar"
        title={trustText("warningsTitle")}
        summary={
          warnings[0]
            ? trustText("warningsSummary", { warning: warnings[0].category })
            : ""
        }
        categoryLabel={trustText("warning")}
        series={[{ key: "count", label: trustText("answers") }]}
        rows={warnings.map(({ category, count }) => ({
          category,
          values: { count },
        }))}
        isLoading={trustState.loading}
        error={trustState.error}
        onRetry={trustState.onRetry}
        emptyHint={trustText("noWarnings")}
      />
      <Section
        title={t("jobs")}
        actions={
          <ReportLink href="/admin/sources/processing?tab=failed">
            {t("openJobs")}
          </ReportLink>
        }
      >
        <SectionState
          isLoading={jobState.loading}
          error={jobState.error}
          onRetry={jobState.onRetry}
          isEmpty={jobs?.items.length === 0}
          emptyTitle={t("noJobs")}
          emptyDescription={t("noJobsHint")}
        >
          <FigureTable
            label={t("jobs")}
            columns={[
              {
                id: "job",
                header: t("job"),
                cell: (row) => row.task_name,
              },
              {
                id: "type",
                header: t("type"),
                wideOnly: true,
                cell: (row) => row.job_type.replaceAll("_", " "),
              },
              {
                id: "queue",
                header: t("queue"),
                wideOnly: true,
                cell: (row) => row.queue_name ?? "-",
              },
              {
                id: "attempts",
                header: t("attempts"),
                align: "end",
                wideOnly: true,
                cell: (row) => figures.number(row.attempt_count),
              },
              {
                id: "retry",
                header: t("retry"),
                cell: (row) => (row.is_retryable ? t("yes") : t("no")),
              },
              {
                id: "when",
                header: t("when"),
                align: "end",
                cell: (row) => (
                  <RelativeDate
                    value={row.last_attempted_at ?? row.created_at}
                  />
                ),
              },
            ]}
            rows={jobs?.items ?? []}
            rowId={(row) => row.id}
          />
        </SectionState>
      </Section>
    </div>
  );
}
