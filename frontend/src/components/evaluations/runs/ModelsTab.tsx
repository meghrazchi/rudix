"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getModelProfileComparisonReport,
  listBenchmarkSuites,
  triggerBenchmarkRun,
  type ProviderProfileSummary,
} from "@/lib/api/evaluations";

const PROFILES = [
  "cloud_baseline",
  "local_profile",
  "fallback_profile",
] as const;
type Profile = (typeof PROFILES)[number];

const METRICS = [
  "retrieval_hit_rate",
  "citation_accuracy_score",
  "faithfulness_score",
  "answer_relevance_score",
  "not_found_rate",
  "latency_ms_average",
  "cost_usd_total",
] as const;
const LOCAL = [
  "invalid_json_rate",
  "timeout_rate",
  "fallback_frequency",
] as const;

/** How the models of the organization did in their checks, side by side. */
export function ModelsTab() {
  const t = useTranslations("evaluations.models");
  const { canManage } = useEvaluationAccess();
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const [open, setOpen] = useState(false);
  const report = useQuery({
    queryKey: ["evaluations", "model-report"],
    queryFn: () => getModelProfileComparisonReport(),
  });
  const profiles = report.data?.profiles ?? [];
  const local = LOCAL.filter((metric) =>
    profiles.some((row) => row.local_model_metrics?.[metric] != null),
  );
  const columns: TableColumn<ProviderProfileSummary>[] = [
    {
      id: "profile",
      header: t("profile"),
      cell: ({ provider_profile: profile, latest_run_id: runId }) => {
        const name = wordFor(PROFILES, profile, (known) =>
          t(`profiles.${known}`),
        );
        return runId ? (
          <Link
            href={`/evaluations/runs/${runId}`}
            className="app-focus rounded hover:underline"
          >
            {name}
          </Link>
        ) : (
          name
        );
      },
    },
    {
      id: "ready",
      header: t("ready"),
      cell: (row) => {
        const verdict = report.data?.release_gate_recommendations.find(
          (item) => item.provider_profile === row.provider_profile,
        );
        if (!verdict) return "-";
        return verdict.is_ready ? (
          t("yes")
        ) : (
          <StateText
            tone="warning"
            label={t("no", { count: verdict.failing_checks.length })}
          />
        );
      },
    },
    {
      id: "runs",
      header: t("checks"),
      align: "end",
      cell: (row) => row.run_count,
    },
    ...METRICS.map(
      (metric): TableColumn<ProviderProfileSummary> => ({
        id: metric,
        header: metricName(metric),
        align: "end",
        cell: (row) => metricValue(metric, row[metric]),
      }),
    ),
    ...local.map(
      (metric): TableColumn<ProviderProfileSummary> => ({
        id: metric,
        header: metricName(metric),
        align: "end",
        cell: (row) => metricValue(metric, row.local_model_metrics?.[metric]),
      }),
    ),
  ];
  return (
    <>
      <PlainTable
        label={t("title")}
        columns={columns}
        rows={profiles}
        rowId={(row) => row.provider_profile}
        toolbarActions={
          canManage ? (
            <Button onClick={() => setOpen(true)}>{t("run")}</Button>
          ) : null
        }
        isLoading={report.isLoading}
        error={report.error}
        onRetry={() => void report.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={t("emptyHint")}
      />
      {open ? <BenchmarkDialog onClose={() => setOpen(false)} /> : null}
    </>
  );
}

function BenchmarkDialog({ onClose }: { onClose: () => void }) {
  const t = useTranslations("evaluations.models");
  const ui = useTranslations("ui");
  const client = useQueryClient();
  const errorText = useErrorText();
  const [chosen, setChosen] = useState("");
  const [profile, setProfile] = useState<Profile>("cloud_baseline");
  const suites = useQuery({
    queryKey: ["evaluations", "benchmark-suites"],
    queryFn: listBenchmarkSuites,
  });
  const items = suites.data?.items ?? [];
  const suite = items.find((item) => item.suite_id === chosen) ?? items[0];
  const start = useMutation({
    mutationFn: (suiteId: string) =>
      triggerBenchmarkRun(suiteId, {
        suite_id: suiteId,
        provider_profile: profile,
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["evaluations"] }),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("run")}
      description={t("runHint")}
      footer={
        <>
          <Button onClick={onClose}>{ui("close")}</Button>
          <Button
            variant="primary"
            loading={start.isPending}
            disabled={!suite}
            onClick={() => start.mutate(suite.suite_id)}
          >
            {t("start")}
          </Button>
        </>
      }
    >
      <SectionState
        isLoading={suites.isLoading}
        error={suites.error}
        onRetry={() => void suites.refetch()}
        isEmpty={items.length === 0}
        emptyTitle={t("noSuites")}
      >
        <div className="space-y-5">
          <Field label={t("suite")} hint={suite?.description}>
            <Select
              value={suite?.suite_id}
              onChange={(event) => setChosen(event.target.value)}
            >
              {items.map((item) => (
                <option key={item.suite_id} value={item.suite_id}>
                  {item.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("profile")}>
            <Select
              value={profile}
              onChange={(event) => setProfile(event.target.value as Profile)}
            >
              {PROFILES.map((value) => (
                <option key={value} value={value}>
                  {t(`profiles.${value}`)}
                </option>
              ))}
            </Select>
          </Field>
          {start.error ? (
            <Notice tone="danger">{errorText(start.error)}</Notice>
          ) : null}
          {start.data ? (
            <Notice tone="success">
              {t("started")}{" "}
              <Link
                href={`/evaluations/runs/${start.data.evaluation_run_id}`}
                className="app-focus text-app-accent rounded font-medium hover:underline"
              >
                {t("openCheck")}
              </Link>
            </Notice>
          ) : null}
        </div>
      </SectionState>
    </Dialog>
  );
}
