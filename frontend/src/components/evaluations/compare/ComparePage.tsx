"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { EarlierComparison } from "@/components/evaluations/compare/EarlierComparison";
import { NewerComparison } from "@/components/evaluations/compare/NewerComparison";
import { useRunTitle } from "@/components/evaluations/runs/use-run-title";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { EmptyState } from "@/components/states/EmptyState";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getReferenceRun,
  getRun,
  listRuns,
  setReferenceRun,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { record, records, text } from "@/lib/evaluations/run-format";

/**
 * This check beside an earlier one of the same set. Without a choice it is the
 * set's reference, otherwise the finished check before this one.
 */
export function ComparePage({ runId }: { runId: string }) {
  const t = useTranslations("evaluations.compare");
  const client = useQueryClient();
  const errorText = useErrorText();
  const title = useRunTitle();
  const { canManage } = useEvaluationAccess();
  const { read, write } = useUrlState();
  const [target, setTarget] = useState(0);

  const run = useQuery({
    queryKey: queryKeys.evaluations.run(runId),
    queryFn: () => getRun(runId),
  });
  const setId = run.data?.evaluation_set_id ?? "";
  const params = { evaluation_set_id: setId, status: "completed", limit: 50 };
  const finished = useQuery({
    queryKey: queryKeys.evaluations.runs(params),
    queryFn: () => listRuns(params),
    enabled: setId !== "",
  });
  const reference = useQuery({
    queryKey: queryKeys.evaluations.referenceRun(setId),
    queryFn: () => getReferenceRun(setId),
    enabled: setId !== "",
  });
  const pinnedId = reference.data?.reference_run_id ?? null;
  const others = (finished.data?.items ?? []).filter(
    (item) => item.evaluation_run_id !== runId,
  );
  const createdAt = run.data?.created_at ?? "";
  const before = others.find((item) => item.created_at < createdAt);
  const requested = read("reference");
  const candidates = [requested, pinnedId, before?.evaluation_run_id];
  const other = candidates.find((id) => id && id !== runId) ?? "";
  const chosen = others.find((item) => item.evaluation_run_id === other);
  // A reference that is older than the listed checks is read on its own.
  const older = useQuery({
    queryKey: queryKeys.evaluations.run(other),
    queryFn: () => getRun(other),
    enabled: other !== "" && finished.isFetched && !chosen,
  });
  const otherRun = chosen ?? older.data;
  const pin = useMutation({
    mutationFn: (id: string | null) => setReferenceRun(setId, id),
    onSuccess: () =>
      client.invalidateQueries({
        queryKey: queryKeys.evaluations.referenceRun(setId),
      }),
  });

  const isLoading =
    run.isLoading ||
    finished.isLoading ||
    reference.isLoading ||
    older.isLoading;
  const newer = run.data?.engine === "v2" && otherRun?.engine === "v2";
  const targets = records(record(run.data?.config).comparison_targets);
  const failure = errorText(pin.error);
  return (
    <DetailTemplate
      title={t("title")}
      description={t("description")}
      back={{ href: `/evaluations/runs/${runId}`, label: t("back") }}
      actions={
        canManage && newer ? (
          <Button
            loading={pin.isPending}
            onClick={() => pin.mutate(other === pinnedId ? null : other)}
          >
            {other === pinnedId ? t("unpin") : t("pin")}
          </Button>
        ) : null
      }
      notice={failure ? <Notice tone="danger">{failure}</Notice> : null}
    >
      <SectionState
        isLoading={isLoading}
        error={run.error ?? finished.error ?? older.error}
        onRetry={() => {
          void run.refetch();
          void finished.refetch();
        }}
      >
        {others.length === 0 && !other ? (
          <EmptyState title={t("nothing")} description={t("nothingHint")} />
        ) : (
          <>
            <div className="grid max-w-3xl gap-4 sm:grid-cols-2">
              <Field label={t("with")}>
                <Select
                  value={other}
                  onChange={(event) => write({ reference: event.target.value })}
                >
                  {other ? null : <option value="">{t("choose")}</option>}
                  {otherRun && !chosen ? (
                    <option value={other}>
                      {t("reference", { name: title(otherRun) })}
                    </option>
                  ) : null}
                  {others.map((item) => (
                    <option
                      key={item.evaluation_run_id}
                      value={item.evaluation_run_id}
                    >
                      {item.evaluation_run_id === pinnedId
                        ? t("reference", { name: title(item) })
                        : title(item)}
                    </option>
                  ))}
                </Select>
              </Field>
              {newer && targets.length > 1 ? (
                <Field label={t("target")}>
                  <Select
                    value={target}
                    onChange={(event) => setTarget(Number(event.target.value))}
                  >
                    {targets.map((entry, index) => (
                      <option key={index} value={index}>
                        {text(entry.label) || index + 1}
                      </option>
                    ))}
                  </Select>
                </Field>
              ) : null}
            </div>
            {!other ? null : newer ? (
              <NewerComparison
                key={`${other}-${target}`}
                runId={runId}
                referenceRunId={other}
                targetIndex={target}
              />
            ) : (
              <EarlierComparison runId={runId} referenceRunId={other} />
            )}
          </>
        )}
      </SectionState>
    </DetailTemplate>
  );
}
