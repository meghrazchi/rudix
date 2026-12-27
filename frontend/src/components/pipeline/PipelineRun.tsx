"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import {
  STEP_TONE,
  resolveParams,
  totalDuration,
  useDuration,
  useStepWords,
} from "@/components/pipeline/pipeline-steps";
import { DetailTemplate } from "@/components/templates";
import {
  Button,
  DataTable,
  SectionState,
  StatusBadge,
  type TableColumn,
} from "@/components/ui";
import { getDocument } from "@/lib/api/documents";
import { isApiClientError } from "@/lib/api/errors";
import {
  fetchPipelineRunGraph,
  resolvePipelineRun,
  type PipelineNode,
} from "@/lib/api/pipeline";
import { queryKeys } from "@/lib/api/query";
import {
  buildPipelineExplorerHref,
  normalizePipelineRunType,
  type PipelineExplorerQueryContext,
} from "@/lib/pipeline-links";

const StepDrawer = dynamic(() =>
  import("@/components/pipeline/StepDrawer").then((m) => m.StepDrawer),
);

const REFRESH_MS = 5000;
const RUN_TONE = { completed: "success", failed: "danger" } as const;

/** What happened to one document, question or test, step by step. */
export function PipelineRun({
  context,
}: {
  context: PipelineExplorerQueryContext;
}) {
  const t = useTranslations("pipeline");
  const words = useStepWords();
  const duration = useDuration();
  const [opened, setOpened] = useState<PipelineNode | null>(null);
  const params = resolveParams(context);
  const found = useQuery({
    queryKey: [...queryKeys.pipeline.all, "resolve", params],
    queryFn: () => resolvePipelineRun(params),
    enabled: context.runId === null,
  });
  const runId = context.runId ?? found.data?.pipeline_run_id ?? null;
  const run = useQuery({
    queryKey: queryKeys.pipeline.run(runId ?? ""),
    queryFn: () => fetchPipelineRunGraph(runId as string),
    enabled: runId !== null,
    refetchInterval: ({ state }) =>
      state.data && ["queued", "running"].includes(state.data.status)
        ? REFRESH_MS
        : false,
  });
  // The name is a help; the steps also show without it.
  const documentId = context.chatMessageId ? null : context.documentId;
  const document = useQuery({
    queryKey: queryKeys.documents.detail(documentId ?? ""),
    queryFn: () => getDocument(documentId as string),
    enabled: documentId !== null,
    retry: false,
  });

  const error = found.error ?? run.error;
  const missing = isApiClientError(error) && error.status === 404;
  const steps = run.data?.nodes ?? [];
  const failed = steps.find((step) => step.status === "failed");
  const total = totalDuration(steps);
  const started = steps.find((step) => step.started_at)?.started_at;
  const kind = normalizePipelineRunType(run.data?.pipeline_type);

  const columns: TableColumn<PipelineNode>[] = [
    {
      id: "step",
      header: t("columns.step"),
      cell: (step) => words.step(step.id, step.label),
    },
    {
      id: "status",
      header: t("columns.status"),
      cell: (step) => (
        <StatusBadge
          tone={STEP_TONE[step.status]}
          label={words.status(step.status)}
        />
      ),
    },
    {
      id: "duration",
      header: t("columns.duration"),
      align: "end",
      cell: (step) => duration(step.duration_ms),
    },
  ];

  return (
    <DetailTemplate
      back={{ href: buildPipelineExplorerHref({}), label: t("back") }}
      title={document.data?.filename ?? t("run.title")}
      description={t("run.description")}
      status={
        run.data ? (
          <StatusBadge
            tone={
              RUN_TONE[run.data.status as keyof typeof RUN_TONE] ?? "neutral"
            }
            label={words.status(run.data.status)}
          />
        ) : null
      }
      actions={
        document.data ? (
          <Button
            href={`/documents/${encodeURIComponent(document.data.document_id)}`}
          >
            {t("run.openDocument")}
          </Button>
        ) : null
      }
      facts={
        run.data
          ? [
              ...(kind
                ? [{ label: t("run.kind"), value: t(`kinds.${kind}`) }]
                : []),
              ...(started
                ? [
                    {
                      label: t("run.started"),
                      value: <RelativeDate value={started} />,
                    },
                  ]
                : []),
              ...(total === null
                ? []
                : [{ label: t("run.total"), value: duration(total) }]),
            ]
          : undefined
      }
    >
      {failed ? (
        <p role="note" className="text-app-ink text-sm">
          {t("run.stoppedAt", { step: words.step(failed.id, failed.label) })}{" "}
          <button
            type="button"
            onClick={() => setOpened(failed)}
            className="app-focus text-app-accent rounded font-medium hover:underline"
          >
            {t("run.why")}
          </button>
        </p>
      ) : null}
      <SectionState
        isLoading={context.runId === null ? found.isPending : run.isPending}
        error={missing ? null : error}
        onRetry={() => void (found.error ? found : run).refetch()}
        isEmpty={missing}
        emptyTitle={t("run.missing")}
        emptyDescription={t("run.missingHint")}
        emptyAction={
          <Link
            href={buildPipelineExplorerHref({})}
            className="app-focus text-app-accent rounded font-medium hover:underline"
          >
            {t("back")}
          </Link>
        }
      >
        <DataTable
          label={t("run.steps")}
          columns={columns}
          columnChoice={false}
          rows={steps}
          rowId={(step) => step.id}
          onRowOpen={setOpened}
          isLoading={run.isPending}
          emptyTitle={t("run.noSteps")}
        />
      </SectionState>
      {opened && runId ? (
        <StepDrawer
          runId={runId}
          step={opened}
          onClose={() => setOpened(null)}
        />
      ) : null}
    </DetailTemplate>
  );
}
