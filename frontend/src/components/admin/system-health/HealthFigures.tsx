"use client";

import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { FigureTable } from "@/components/admin/insights/FigureTable";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { StatTile } from "@/components/ui/StatTile";
import type { ObservabilitySnapshot } from "@/lib/api/observability";

/** Shares of failures from which the page speaks of a problem. */
const LIMITS = { requests: 0.05, ai: 0.1, jobs: 0.05, documents: 0.1 };
const FAILED_JOBS = "/admin/sources/processing?tab=failed";
const TOP_MODELS = 5;

/** What fails and how long it takes, for requests, AI calls and documents. */
export function HealthFigures({ data }: { data: ObservabilitySnapshot }) {
  const t = useTranslations("systemHealth.overview");
  const figures = useFigures();
  const {
    api_metrics: api,
    llm_metrics: ai,
    indexing_metrics: jobs,
    storage_metrics: storage,
  } = data;
  const share = (value: number | null) =>
    value === null ? null : figures.finePercent(value);
  const time = (value: number | null) =>
    value === null ? null : figures.seconds(value);
  const failed = {
    requests: api.error_rate,
    ai: ai.error_rate,
    jobs: jobs.success_rate === null ? null : 1 - jobs.success_rate,
    documents: storage.total_documents
      ? storage.failed_documents / storage.total_documents
      : null,
  };
  const problems = (["requests", "ai", "jobs", "documents"] as const).flatMap(
    (key) => {
      const value = failed[key];
      return value !== null && value > LIMITS[key] ? [{ key, value }] : [];
    },
  );
  const measured = Object.values(failed).some((value) => value !== null);
  const fact = (key: string, value: number) => ({
    label: t(key),
    value: figures.number(value),
  });

  return (
    <div className="space-y-6">
      {problems.length > 0 ? (
        <ul aria-label={t("problems")} className="space-y-1.5">
          {problems.map(({ key, value }) => (
            <li key={key} className="text-app-danger text-base font-medium">
              {t(`problem.${key}`, { share: figures.finePercent(value) })}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-app-ink text-base">
          {measured ? t("fine") : t("nothing")}
        </p>
      )}
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label={t("failedRequests")}
          value={share(failed.requests)}
          emptyHint={t("noRequests")}
        />
        <StatTile
          label={t("requestTime")}
          value={time(api.avg_latency_ms)}
          emptyHint={t("noRequests")}
        />
        <StatTile
          label={t("failedAi")}
          value={share(failed.ai)}
          emptyHint={t("noAi")}
        />
        <StatTile
          label={t("failedJobs")}
          value={share(failed.jobs)}
          emptyHint={t("noJobs")}
          href={FAILED_JOBS}
        />
      </div>
      <Section title={t("more")}>
        <FactList
          facts={[
            fact("requests", api.total_requests),
            { label: t("slowRequests"), value: time(api.p95_latency_ms) },
            fact("aiCalls", ai.total_events),
            { label: t("aiTime"), value: time(ai.avg_latency_ms) },
            fact("jobs", jobs.total_jobs),
            fact("jobsDone", jobs.succeeded_jobs),
            fact("jobsRunning", jobs.in_progress_jobs),
            fact("jobsFailed", jobs.failed_jobs),
            fact("documents", storage.total_documents),
            fact("documentsReady", storage.indexed_documents),
            fact("documentsWaiting", storage.pending_documents),
            fact("documentsFailed", storage.failed_documents),
            fact("chunks", storage.total_chunks),
          ]}
        />
      </Section>
      {ai.top_models.length > 0 ? (
        <Section title={t("models")}>
          <FigureTable
            label={t("models")}
            columns={[
              {
                id: "model",
                header: t("model"),
                cell: (row) => row.model_name,
              },
              {
                id: "calls",
                header: t("aiCalls"),
                align: "end",
                cell: (row) => figures.number(row.event_count),
              },
              {
                id: "failed",
                header: t("failed"),
                align: "end",
                cell: (row) => figures.number(row.error_count),
              },
            ]}
            rows={ai.top_models.slice(0, TOP_MODELS)}
            rowId={(row) => row.model_name}
          />
        </Section>
      ) : null}
    </div>
  );
}
