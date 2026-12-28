"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import {
  downloadQualityGateReport,
  overrideQualityGateRun,
  type QualityGateRunResponse,
} from "@/lib/api/quality-gates";
import { downloadBlob, shortId } from "@/lib/evaluations/run-format";

const TONE = {
  passed: "neutral",
  failed: "danger",
  overridden: "warning",
} as const;

/** The server accepts a reason of 10 to 2000 characters. */
const MIN_REASON = 10;

/** One result: what was missed, by how much, and who accepted it anyway. */
export function PassMarkResult({
  result,
  resultsKey,
}: {
  result: QualityGateRunResponse;
  resultsKey: readonly unknown[];
}) {
  const t = useTranslations("evaluations.passMarks");
  const ui = useTranslations("ui");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const errorText = useErrorText();
  const client = useQueryClient();
  const { canManage } = useEvaluationAccess();
  const [accepting, setAccepting] = useState(false);
  const [reason, setReason] = useState("");
  const id = result.gate_run_id;
  const accept = useMutation({
    mutationFn: () => overrideQualityGateRun(id, { reason: reason.trim() }),
    onSuccess: async () => {
      setAccepting(false);
      await client.invalidateQueries({ queryKey: resultsKey });
    },
  });
  const download = useMutation({
    mutationFn: async () =>
      downloadBlob(
        await downloadQualityGateReport(id),
        `pass-mark-${shortId(id)}.json`,
      ),
  });
  const failure = errorText(accept.error ?? download.error);
  return (
    <li className="border-app-border space-y-2 border-t py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex flex-wrap items-center gap-x-3">
          <StateText
            tone={TONE[result.verdict]}
            label={t(`verdicts.${result.verdict}`)}
          />
          <span className="text-app-ink-subtle">
            <When value={result.created_at} />
          </span>
        </p>
        <div className="flex flex-wrap gap-2">
          {result.evaluation_run_id ? (
            <Button
              size="sm"
              variant="ghost"
              href={`/evaluations/runs/${result.evaluation_run_id}`}
            >
              {t("openRun")}
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            loading={download.isPending}
            onClick={() => download.mutate()}
          >
            {t("report")}
          </Button>
          {canManage && result.verdict === "failed" && !accepting ? (
            <Button size="sm" onClick={() => setAccepting(true)}>
              {t("accept")}
            </Button>
          ) : null}
        </div>
      </div>
      {result.failed_checks.length ? (
        <ul className="list-disc ps-5">
          {result.failed_checks.map((check) => (
            <li key={check.metric}>
              {t("missed", {
                name: metricName(check.metric),
                actual: metricValue(check.metric, check.actual),
                limit: metricValue(check.metric, check.threshold),
              })}
            </li>
          ))}
        </ul>
      ) : null}
      {result.override_reason ? (
        <p className="text-app-ink-muted">
          {t("acceptedBecause")} <bdi>{result.override_reason}</bdi>
        </p>
      ) : null}
      {accepting ? (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            accept.mutate();
          }}
        >
          <Field label={t("reason")} hint={t("reasonHint")}>
            <Textarea
              rows={2}
              maxLength={2000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
          <div className="flex gap-2">
            <Button
              type="submit"
              size="sm"
              loading={accept.isPending}
              disabled={reason.trim().length < MIN_REASON}
            >
              {t("accept")}
            </Button>
            <Button size="sm" onClick={() => setAccepting(false)}>
              {ui("cancel")}
            </Button>
          </div>
        </form>
      ) : null}
      {failure ? (
        <p role="alert" className="text-app-danger">
          {failure}
        </p>
      ) : null}
    </li>
  );
}
