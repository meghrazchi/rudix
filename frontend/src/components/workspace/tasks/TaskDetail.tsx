"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { EffectivePolicyPanel } from "@/components/admin/agent-policy/EffectivePolicyPanel";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import { Tabs } from "@/components/ui/Tabs";
import { AgentRunProgress } from "@/components/workspace/AgentRunProgress";
import {
  isTerminal,
  POLL_INTERVAL_MS,
  WORKFLOW_POLL_INTERVAL_MS,
} from "@/components/workspace/tasks/task-format";
import { TaskAnswer } from "@/components/workspace/tasks/TaskAnswer";
import {
  ApprovalHistory,
  PendingApprovals,
} from "@/components/workspace/tasks/TaskApprovals";
import { TaskStatus } from "@/components/workspace/tasks/TaskParts";
import { reportOf, TaskReport } from "@/components/workspace/tasks/TaskReport";
import { StepList, ToolCallList } from "@/components/workspace/tasks/TaskSteps";
import { WorkflowSteps } from "@/components/workspace/tasks/WorkflowSteps";
import {
  cancelAgentRun,
  getAgentRun,
  retryAgentRun,
  type AgentRunDetailResponse,
} from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

function TaskHeader({
  run,
  runId,
}: {
  run: AgentRunDetailResponse;
  runId: string;
}) {
  const t = useTranslations("agentWorkspace");
  const queryClient = useQueryClient();
  const cancel = useMutation({
    mutationFn: () => cancelAgentRun(runId),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "agent.run.cancel");
      await queryClient.invalidateQueries({
        queryKey: queryKeys.agent.run(runId),
      });
    },
  });
  const retry = useMutation({
    mutationFn: () => retryAgentRun(runId),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.agent.all }),
  });
  const failure = cancel.error ?? retry.error;

  return (
    <header>
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <h2 className="text-app-ink max-w-3xl min-w-0 flex-1 basis-64 text-lg leading-7 font-semibold">
          <bdi>{run.objective ?? t("untitledRun")}</bdi>
        </h2>
        <div className="flex flex-wrap gap-2">
          {run.can_retry ? (
            <Button
              size="sm"
              variant="primary"
              loading={retry.isPending}
              onClick={() => retry.mutate()}
            >
              {t("tryAgain")}
            </Button>
          ) : null}
          <Button
            size="sm"
            href={`/workspace/agent/${encodeURIComponent(runId)}/trace`}
          >
            {t("viewTrace")}
          </Button>
          {isTerminal(run.status) ? null : (
            <Button
              size="sm"
              loading={cancel.isPending}
              onClick={() => cancel.mutate()}
            >
              {t(cancel.isPending ? "cancelling" : "cancelRun")}
            </Button>
          )}
        </div>
      </div>
      <div className="text-app-ink-subtle mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <TaskStatus status={run.status} />
        {run.started_at ? (
          <span>
            {t("started")} <RelativeDate value={run.started_at} />
          </span>
        ) : null}
        {run.trace_request_id ? (
          <span>
            {t("traceId")}: <bdi>{run.trace_request_id}</bdi>
          </span>
        ) : null}
      </div>
      {failure ? (
        <p role="alert" className="text-app-danger mt-2 text-sm">
          {getApiErrorMessage(failure)}
        </p>
      ) : null}
      {run.status === "failed" && run.error_message ? (
        <div role="alert" className="text-app-danger mt-3 text-sm">
          <p className="font-medium">{t("runFailed")}</p>
          <p>{run.error_message}</p>
          {run.can_retry ? (
            <p className="text-app-ink-muted mt-1">{t("tryAgainHint")}</p>
          ) : null}
        </div>
      ) : null}
    </header>
  );
}

function TaskBody({
  run,
  runId,
}: {
  run: AgentRunDetailResponse;
  runId: string;
}) {
  const t = useTranslations("agentWorkspace");
  const report = reportOf(run);
  const pending = run.approvals.filter(({ status }) => status === "pending");
  const decided = run.approvals.filter(({ status }) => status !== "pending");
  return (
    <div className="space-y-6">
      <TaskHeader run={run} runId={runId} />
      <PendingApprovals approvals={pending} runId={runId} />
      {run.workflow_type && run.status !== "completed" ? (
        <WorkflowSteps run={run} />
      ) : null}
      {report ? (
        <TaskReport run={run} report={report} />
      ) : (
        <TaskAnswer run={run} />
      )}
      <Tabs
        label={t("detailTabs")}
        param="view"
        tabs={[
          {
            id: "steps",
            label: t("steps"),
            content: (
              <div className="space-y-6">
                <AgentRunProgress run={run} />
                {run.steps.length > 0 ? (
                  <section>
                    <h3 className="text-app-ink mb-2 font-medium">
                      {t("reasoningTimeline")}
                    </h3>
                    <StepList steps={run.steps} />
                  </section>
                ) : null}
              </div>
            ),
          },
          {
            id: "tools",
            label: t("toolCalls"),
            count: run.tool_calls.length,
            content:
              run.tool_calls.length > 0 ? (
                <ToolCallList toolCalls={run.tool_calls} />
              ) : (
                <p className="text-app-ink-muted text-sm">
                  {t("noTools.description")}
                </p>
              ),
          },
          {
            id: "policy",
            label: t("effectivePolicy"),
            content: <EffectivePolicyPanel runId={runId} />,
          },
        ]}
      />
      <ApprovalHistory approvals={decided} />
    </div>
  );
}

/** One task: what it waits for, its answer, and how it got there. */
export function TaskDetail({ runId }: { runId: string }) {
  // Step progress has no realtime event (only run-level status): keep polling.
  const interval = useRealtimeAwareInterval(
    (query: {
      state: { data?: { status: string; workflow_type?: string | null } };
    }) => {
      const data = query.state.data;
      if (!data) return POLL_INTERVAL_MS;
      if (isTerminal(data.status)) return false;
      return data.workflow_type ? WORKFLOW_POLL_INTERVAL_MS : POLL_INTERVAL_MS;
    },
    { covered: false },
  );
  const query = useQuery({
    queryKey: queryKeys.agent.run(runId),
    queryFn: () => getAgentRun(runId),
    refetchInterval: interval,
    refetchIntervalInBackground: false,
  });
  return (
    <SectionState
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {query.data ? <TaskBody run={query.data} runId={runId} /> : null}
    </SectionState>
  );
}
