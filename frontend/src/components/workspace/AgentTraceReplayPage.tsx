"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Download, Share2 } from "lucide-react";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import { ShareTraceDialog } from "@/components/workspace/tasks/ShareTraceDialog";
import { TaskStatus } from "@/components/workspace/tasks/TaskParts";
import { TraceTimeline } from "@/components/workspace/tasks/TraceTimeline";
import {
  exportAgentRunTrace,
  getAgentRunTrace,
  type AgentTraceResponse,
} from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

const WORKSPACE_PATH = "/workspace/agent";

function download(data: unknown, filename: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/** Facts of the task, without the ones it does not have. */
function useTraceFacts(trace: AgentTraceResponse) {
  const t = useTranslations("agentWorkspace.trace");
  const date = (value: string | null | undefined) =>
    value ? <RelativeDate value={value} /> : null;
  return [
    { label: t("started"), value: date(trace.started_at) },
    { label: t("completed"), value: date(trace.completed_at) },
    { label: t("cancelled"), value: date(trace.cancelled_at) },
    { label: t("steps"), value: String(trace.step_count) },
    { label: t("toolCalls"), value: String(trace.tool_call_count) },
    {
      label: t("cost"),
      value: trace.total_cost_usd
        ? `$${parseFloat(trace.total_cost_usd).toFixed(6)}`
        : null,
    },
    { label: t("surface"), value: <bdi>{trace.surface}</bdi> },
    {
      label: t("traceId"),
      value: trace.trace_request_id ? (
        <bdi className="break-all">{trace.trace_request_id}</bdi>
      ) : null,
    },
  ].filter(({ value }) => value !== null);
}

function Trace({ runId, trace }: { runId: string; trace: AgentTraceResponse }) {
  const t = useTranslations("agentWorkspace.trace");
  const [isSharing, setIsSharing] = useState(false);
  const facts = useTraceFacts(trace);
  const exporting = useMutation({
    mutationFn: () => exportAgentRunTrace(runId),
    onSuccess: (data) => download(data, `trace-${runId.slice(0, 8)}.json`),
  });

  return (
    <DetailTemplate
      title={t("title")}
      description={<bdi>{trace.objective ?? t("noObjective")}</bdi>}
      status={<TaskStatus status={trace.status} />}
      back={{ href: WORKSPACE_PATH, label: t("back") }}
      actions={
        <>
          <Button
            icon={<Download aria-hidden="true" className="h-4 w-4" />}
            loading={exporting.isPending}
            onClick={() => exporting.mutate()}
          >
            {t(exporting.isPending ? "exporting" : "export")}
          </Button>
          <Button
            icon={<Share2 aria-hidden="true" className="h-4 w-4" />}
            onClick={() => setIsSharing(true)}
          >
            {t("shareAction")}
          </Button>
        </>
      }
      facts={facts}
    >
      {exporting.isError ? (
        <p role="alert" className="text-app-danger text-sm">
          {getApiErrorMessage(exporting.error)}
        </p>
      ) : null}
      {trace.error_message ? (
        <p role="alert" className="text-app-danger text-sm">
          {t("error")}: {trace.error_message}
        </p>
      ) : null}
      {trace.redacted ? (
        <p className="text-app-ink-muted text-sm">{t("redacted")}</p>
      ) : null}
      {trace.shared_via_token ? (
        <p className="text-app-ink-muted text-sm">{t("viaLink")}</p>
      ) : null}
      <section>
        <h2 className="text-app-ink mb-2 font-medium">
          {t("timeline")}{" "}
          <span className="text-app-ink-subtle text-sm font-normal">
            {t("eventCount", { count: trace.total_events })}
          </span>
        </h2>
        {trace.timeline.length === 0 ? (
          <p className="text-app-ink-muted text-sm">{t("noEvents")}</p>
        ) : (
          <TraceTimeline events={trace.timeline} />
        )}
      </section>
      {isSharing ? (
        <ShareTraceDialog runId={runId} onClose={() => setIsSharing(false)} />
      ) : null}
    </DetailTemplate>
  );
}

/** Every step of one agent task, for a check or for support. */
export function AgentTraceReplayPage({ runId }: { runId: string }) {
  const t = useTranslations("agentWorkspace.trace");
  const query = useQuery({
    queryKey: queryKeys.agent.trace(runId),
    queryFn: () => getAgentRunTrace(runId),
    enabled: !!runId,
  });
  if (query.data) return <Trace runId={runId} trace={query.data} />;
  return (
    <PageContainer>
      <PageHeader
        title={t("title")}
        back={{ href: WORKSPACE_PATH, label: t("back") }}
      />
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {null}
      </SectionState>
    </PageContainer>
  );
}
