"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { RowMenu, type MenuAction } from "@/components/admin/kit/RowMenu";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import {
  exportRun,
  getReferenceRun,
  runAction,
  setReferenceRun,
  type RunDetail,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import {
  downloadBlob,
  isActiveRun,
  shortId,
} from "@/lib/evaluations/run-format";
import { buildPipelineExplorerHref } from "@/lib/pipeline-links";

/** Check again or stop, compare, and the less common actions in a menu. */
export function RunActions({
  run,
  onFailure,
}: {
  run: RunDetail;
  /** Text of the last failed action, or null once another one starts. */
  onFailure: (text: string | null) => void;
}) {
  const t = useTranslations("evaluations.run");
  const router = useRouter();
  const client = useQueryClient();
  const errorText = useErrorText();
  const { canManage } = useEvaluationAccess();
  const runId = run.evaluation_run_id;
  const setId = run.evaluation_set_id;
  const active = isActiveRun(run.status);
  // Only runs of the newer engine can be stopped, retried or be a reference.
  const newer = run.engine === "v2";
  const report = {
    onMutate: () => onFailure(null),
    onError: (error: unknown) => onFailure(errorText(error)),
  };

  const act = useMutation({
    ...report,
    mutationFn: (name: "cancel" | "retry" | "rerun") => runAction(runId, name),
    onSuccess: async (result, name) => {
      await client.invalidateQueries({ queryKey: ["evaluations"] });
      if (name === "rerun") {
        router.push(`/evaluations/runs/${result.evaluation_run_id}`);
      }
    },
  });
  const download = useMutation({
    ...report,
    mutationFn: async (format: "csv" | "json") =>
      downloadBlob(
        await exportRun(runId, format),
        `evaluation-run-${shortId(runId)}.${format}`,
      ),
  });
  const canPin = canManage && newer && run.status === "completed";
  const reference = useQuery({
    queryKey: queryKeys.evaluations.referenceRun(setId),
    queryFn: () => getReferenceRun(setId),
    enabled: canPin,
  });
  const isReference = reference.data?.reference_run_id === runId;
  const pin = useMutation({
    ...report,
    mutationFn: () => setReferenceRun(setId, isReference ? null : runId),
    onSuccess: () =>
      client.invalidateQueries({
        queryKey: queryKeys.evaluations.referenceRun(setId),
      }),
  });

  const menu: MenuAction[] = [];
  if (canManage && !active && (run.progress?.items_retryable ?? 0) > 0) {
    menu.push({ label: t("retry"), onSelect: () => act.mutate("retry") });
  }
  if (canPin && reference.data) {
    menu.push({
      label: isReference ? t("unpin") : t("pin"),
      disabled: pin.isPending,
      onSelect: () => pin.mutate(),
    });
  }
  menu.push(
    { label: t("exportCsv"), onSelect: () => download.mutate("csv") },
    { label: t("exportJson"), onSelect: () => download.mutate("json") },
    {
      label: t("pipeline"),
      onSelect: () =>
        router.push(
          buildPipelineExplorerHref({
            runType: "evaluation.run",
            evaluationRunId: runId,
          }),
        ),
    },
  );
  return (
    <>
      <RowMenu name={t("title")} actions={menu} />
      {active ? null : (
        <Button href={`/evaluations/runs/${runId}/compare`}>
          {t("compare")}
        </Button>
      )}
      {canManage && active && newer && run.status !== "cancelling" ? (
        <Button loading={act.isPending} onClick={() => act.mutate("cancel")}>
          {t("stop")}
        </Button>
      ) : null}
      {canManage && !active ? (
        <Button
          variant="primary"
          loading={act.isPending}
          onClick={() => act.mutate("rerun")}
        >
          {t("again")}
        </Button>
      ) : null}
    </>
  );
}
