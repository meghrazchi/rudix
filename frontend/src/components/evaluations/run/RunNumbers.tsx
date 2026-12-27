"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { MetricReport } from "@/components/evaluations/run/MetricReport";
import { LANGUAGES } from "@/components/evaluations/set-detail/question-form";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";
import type { RunDetail } from "@/lib/api/evaluation-runs";
import { getLanguageBreakdown } from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import {
  isActiveRun,
  record,
  records,
  text,
  type JsonRecord,
} from "@/lib/evaluations/run-format";

const SUMMARY = [
  "overall_score",
  "retrieval_hit_rate",
  "citation_accuracy_score",
  "faithfulness_score",
  "answer_relevance_score",
  "not_found_rate",
  "latency_ms_average",
  "latency_ms_p95",
  "cost_usd_total",
  "invalid_json_rate",
  "timeout_rate",
  "fallback_frequency",
] as const;

/** Every number of a check. Only what the server measured is listed. */
export function RunNumbers({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.numbers");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const summary = record(run.summary);
  const known = SUMMARY.filter((name) => typeof summary[name] === "number");
  const targets = records(summary.comparison_targets);

  if (known.length === 0 && targets.length === 0) {
    return (
      <p className="text-app-ink-muted text-sm">
        {isActiveRun(run.status) ? t("later") : t("none")}
      </p>
    );
  }
  return (
    <div className="space-y-8">
      <Facts
        columns={3}
        items={known.map((name) => ({
          label: metricName(name),
          value: metricValue(name, summary[name]),
        }))}
      />
      {targets.length > 1 ? <Splittings targets={targets} /> : null}
      <Best title={t("byDocumentType")} value={summary.best_by_document_type} />
      <Best title={t("byUseCase")} value={summary.best_by_use_case} />
      <MetricReport summary={summary} />
      <LazyDisclosure label={t("byLanguage")}>
        <ByLanguage runId={run.evaluation_run_id} />
      </LazyDisclosure>
    </div>
  );
}

const TARGET_METRICS = [
  "overall_score",
  "retrieval_hit_rate",
  "citation_accuracy_score",
  "faithfulness_score",
  "not_found_rate",
] as const;

/** The compared ways of splitting documents. */
function Splittings({ targets }: { targets: JsonRecord[] }) {
  const t = useTranslations("evaluations.numbers");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const rows = targets.map((target, index) => ({
    target,
    name: text(target.label) || t("target", { number: index + 1 }),
    flags: records(target.regression_flags),
  }));
  return (
    <Section title={t("splittings")} description={t("splittingsHint")}>
      <PlainTable
        label={t("splittings")}
        rows={rows}
        rowId={(row) => row.name}
        columns={[
          { id: "name", header: t("name"), cell: (row) => row.name },
          ...TARGET_METRICS.map((metric) => ({
            id: metric,
            header: metricName(metric),
            align: "end" as const,
            cell: (row: (typeof rows)[number]) =>
              metricValue(metric, row.target[metric]),
          })),
          {
            id: "passages",
            header: t("passages"),
            align: "end",
            cell: (row) =>
              metricValue("chunk_count", row.target.chunk_count_total),
          },
          {
            id: "below",
            header: t("below"),
            cell: ({ flags }) =>
              flags.length ? (
                <StateText
                  tone="warning"
                  label={flags
                    .map((flag) => metricName(text(flag.metric)))
                    .join(", ")}
                />
              ) : (
                t("nothing")
              ),
          },
        ]}
      />
    </Section>
  );
}

function Best({ title, value }: { title: string; value: unknown }) {
  const metricValue = useMetricValue();
  const entries = Object.entries(record(value));
  if (entries.length === 0) return null;
  return (
    <Section title={title}>
      <Facts
        columns={3}
        items={entries.map(([name, entry]) => ({
          label: name,
          value: `${text(record(entry).label) || "-"} (${metricValue("score", record(entry).score)})`,
        }))}
      />
    </Section>
  );
}

function ByLanguage({ runId }: { runId: string }) {
  const t = useTranslations("evaluations.numbers");
  const names = useTranslations("evaluations.question.languages");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const query = useQuery({
    queryKey: queryKeys.evaluations.languageBreakdown(runId),
    queryFn: () => getLanguageBreakdown(runId),
  });
  const metrics = [
    "retrieval_hit_rate",
    "citation_accuracy_score",
    "faithfulness_score",
    "answer_relevance_score",
    "not_found_rate",
    "language_adherence_score",
  ] as const;
  type Row = NonNullable<typeof query.data>["items"][number];
  return (
    <PlainTable<Row>
      label={t("byLanguage")}
      rows={query.data?.items ?? []}
      rowId={(row) => row.language}
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
      emptyTitle={t("noLanguages")}
      columns={[
        {
          id: "language",
          header: t("language"),
          cell: ({ language }) => {
            const known = LANGUAGES.find((code) => code === language);
            return known ? names(known) : language;
          },
        },
        {
          id: "questions",
          header: t("questions"),
          align: "end",
          cell: (row) =>
            row.has_insufficient_coverage
              ? t("tooFew", { count: row.question_count })
              : row.question_count,
        },
        ...metrics.map((metric) => ({
          id: metric,
          header: metricName(metric),
          align: "end" as const,
          cell: (row: Row) => metricValue(metric, row[metric]),
        })),
      ]}
    />
  );
}
