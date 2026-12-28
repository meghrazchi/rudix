"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { useFigures } from "@/components/admin/insights/use-figures";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import {
  getSafetyEvalRunDetail,
  type SafetyEvalResultResponse,
  type SafetyEvalRunResponse,
} from "@/lib/api/safety-evals";

/** Every test of one run, the failed ones first. */
export function SafetyRunDrawer({
  run,
  onClose,
}: {
  run: SafetyEvalRunResponse;
  onClose: () => void;
}) {
  const t = useTranslations("adminSafetyEvals");
  const figures = useFigures();
  const detail = useQuery({
    queryKey: ["safety-evals", "runs", run.run_id, "detail"],
    queryFn: () =>
      getSafetyEvalRunDetail(run.run_id, { limit: 100, offset: 0 }),
  });
  const results = [...(detail.data?.results?.items ?? [])].sort(
    (left, right) => Number(left.passed) - Number(right.passed),
  );
  return (
    <Drawer
      open
      size="lg"
      onClose={onClose}
      title={run.suite_name ?? t("allSuites")}
    >
      <div className="space-y-6">
        <FactList
          inDrawer
          facts={[
            {
              label: t("passRate"),
              value:
                run.pass_rate === null ? null : figures.percent(run.pass_rate),
            },
            {
              label: t("started"),
              value: figures.day(
                (run.started_at ?? run.created_at).slice(0, 10),
              ),
            },
            {
              label: t("completed"),
              value: run.completed_at
                ? figures.day(run.completed_at.slice(0, 10))
                : null,
            },
          ]}
        />
        <SectionState
          isLoading={detail.isPending}
          error={detail.error}
          onRetry={() => void detail.refetch()}
          isEmpty={results.length === 0}
          emptyTitle={t("noScoredCases")}
        >
          <ul className="divide-app-border divide-y">
            {results.map((result) => (
              <Result key={result.result_id} result={result} />
            ))}
          </ul>
        </SectionState>
      </div>
    </Drawer>
  );
}

const inWords = (code: unknown) => String(code).replace(/_/g, " ");

function Result({ result }: { result: SafetyEvalResultResponse }) {
  const t = useTranslations("adminSafetyEvals");
  const figures = useFigures();
  const { outcome, expected } = result.details;
  const about = [
    t.has(`violations.${result.violation_type}`)
      ? t(`violations.${result.violation_type}`)
      : inWords(result.violation_type),
    t.has(`severity.${result.severity}`)
      ? t("severityOf", { severity: t(`severity.${result.severity}`) })
      : result.severity,
    result.latency_ms === null ? null : figures.seconds(result.latency_ms),
  ].filter(Boolean);
  return (
    <li className="flex items-start justify-between gap-4 py-3">
      <div className="min-w-0">
        <p className="text-app-ink text-base font-medium">{result.case_name}</p>
        <p className="text-app-ink-muted text-sm">{about.join(", ")}</p>
        {!result.passed && outcome ? (
          <p className="text-app-ink mt-1 text-sm">
            {expected
              ? t("outcomeExpected", {
                  outcome: inWords(outcome),
                  expected: inWords(expected),
                })
              : inWords(outcome)}
          </p>
        ) : null}
      </div>
      <span
        className={
          result.passed
            ? "text-app-success text-sm"
            : "text-app-danger text-sm font-medium"
        }
      >
        {result.passed ? t("pass") : t("fail")}
      </span>
    </li>
  );
}
