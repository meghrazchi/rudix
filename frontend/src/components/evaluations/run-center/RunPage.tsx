"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { exportRun, getRun, runAction } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import {
  downloadBlob,
  isActiveRun,
  shortId,
} from "@/lib/evaluations/run-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

import { RunItems } from "./RunItems";
import { RunMetrics } from "./RunMetrics";
import { RunOverview } from "./RunOverview";
import {
  ActionError,
  buttonClass,
  linkClass,
  Page,
  QueryGate,
  useCanManage,
} from "./ui";

/** The full view of single task runs; loads only when such a run is opened. */
const EarlierRunView = dynamic(
  () =>
    import("@/components/evaluations/EvaluationsPage").then(
      (module) => module.EvaluationsPage,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={6} /> },
);

export function RunPage({ runId }: { runId: string }) {
  const t = useTranslations("evaluations.runCenter.run");
  const router = useRouter();
  const client = useQueryClient();
  const canManage = useCanManage();
  const interval = useRealtimeAwareInterval(
    (query: { state: { status: string; data?: { status: string } } }) =>
      query.state.status !== "error" && isActiveRun(query.state.data?.status)
        ? 4_000
        : false,
  );
  const run = useQuery({
    queryKey: queryKeys.evaluations.run(runId),
    queryFn: () => getRun(runId),
    refetchInterval: interval,
  });
  const action = useMutation({
    mutationFn: (name: "cancel" | "retry" | "rerun") => runAction(runId, name),
    onSuccess: async (result, name) => {
      await client.invalidateQueries({ queryKey: ["evaluations"] });
      if (name === "rerun") {
        router.push(`/evaluations/runs/${result.evaluation_run_id}`);
      }
    },
  });
  const download = useMutation({
    mutationFn: async (format: "csv" | "json") => {
      downloadBlob(
        await exportRun(runId, format),
        `evaluation-run-${shortId(runId)}.${format}`,
      );
    },
  });

  const data = run.data;
  const active = isActiveRun(data?.status);
  const button = (label: string, onClick: () => void) => (
    <button
      type="button"
      className={buttonClass}
      disabled={action.isPending || download.isPending}
      onClick={onClick}
    >
      {label}
    </button>
  );

  const actions = data ? (
    <>
      {canManage && active && data.status !== "cancelling"
        ? button(t("cancel"), () => action.mutate("cancel"))
        : null}
      {canManage && !active && (data.progress?.items_retryable ?? 0) > 0
        ? button(t("retry"), () => action.mutate("retry"))
        : null}
      {canManage && !active
        ? button(t("rerun"), () => action.mutate("rerun"))
        : null}
      {button(t("exportCsv"), () => download.mutate("csv"))}
      {button(t("exportJson"), () => download.mutate("json"))}
      <Link className={linkClass} href={`/evaluations/runs/${runId}/compare`}>
        {t("compare")}
      </Link>
    </>
  ) : null;
  const failure = <ActionError error={action.error ?? download.error} />;

  // Runs of the single task engine keep the full earlier view: metrics, comparison,
  // every result with its filters and paging.
  if (data && data.engine !== "v2") {
    return (
      <>
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-2 p-4">
          <div className="flex flex-wrap justify-end gap-2">{actions}</div>
          {failure}
        </div>
        <EarlierRunView initialRunId={runId} />
      </>
    );
  }

  return (
    <Page title={t("title", { id: shortId(runId) })} actions={actions}>
      {failure}
      <QueryGate query={run}>
        {data ? (
          <>
            <RunOverview run={data} />
            <RunMetrics summary={data.summary} />
            <RunItems run={data} />
          </>
        ) : null}
      </QueryGate>
    </Page>
  );
}
