import { useTranslations } from "next-intl";

import { agentRunStatusClass } from "@/components/chat/chat-session-utils";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import { AgentRunProgress } from "@/components/workspace/AgentRunProgress";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";

export function AgentRunTimeline({
  agentRun,
  canDecideApprovals,
}: {
  agentRun: AgentRunTimelineController;
  canDecideApprovals: boolean;
}) {
  const tc = useTranslations("chat.page");
  const {
    selectedAgentRunId,
    selectedAgentRunQuery,
    decideApprovalMutation,
    handleApprovalDecision,
  } = agentRun;

  return (
    <>
      {selectedAgentRunId ? (
        <div className="mt-4">
          <p className="text-app-ink mb-2 text-xs font-semibold">
            {tc("agentTimeline")}
          </p>
          {selectedAgentRunQuery.isLoading ? (
            <LoadingState compact title={tc("loadingTimeline")} />
          ) : selectedAgentRunQuery.isError ? (
            <ErrorState
              compact
              error={selectedAgentRunQuery.error}
              description={getApiErrorMessage(selectedAgentRunQuery.error)}
              onRetry={() => {
                void selectedAgentRunQuery.refetch();
              }}
            />
          ) : selectedAgentRunQuery.data ? (
            <div className="text-app-ink space-y-1.5 text-xs">
              <div className="border-app-border flex flex-wrap items-center gap-2 rounded border px-2 py-1.5">
                <span
                  className={agentRunStatusClass(
                    selectedAgentRunQuery.data.status,
                  )}
                >
                  {selectedAgentRunQuery.data.status}
                </span>
                <span className="text-app-ink-muted truncate">
                  {tc("agentRunShortId", {
                    id: selectedAgentRunQuery.data.run_id.slice(0, 8),
                  })}
                </span>
              </div>
              <AgentRunProgress run={selectedAgentRunQuery.data} compact />
              {selectedAgentRunQuery.data.approvals.length > 0 && (
                <p className="text-app-ink text-xs font-semibold">
                  {tc("approvalsTitle")}
                </p>
              )}
              {selectedAgentRunQuery.data.approvals
                .filter((a) => a.status === "pending")
                .map((approval) => (
                  <div
                    key={approval.approval_id}
                    className="border-app-warning/25 bg-app-warning-soft rounded border px-2 py-2"
                  >
                    <p className="text-app-warning mb-1 text-xs">
                      {approval.request_summary ?? tc("approvalNeeded")}
                    </p>
                    {canDecideApprovals && (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={decideApprovalMutation.isPending}
                          onClick={() => {
                            void handleApprovalDecision({
                              runId: selectedAgentRunQuery.data.run_id,
                              approvalId: approval.approval_id,
                              status: "approved",
                            });
                          }}
                          className="border-app-success/25 bg-app-success-soft text-app-success rounded border px-2 py-0.5 text-xs font-semibold disabled:opacity-60"
                        >
                          {tc("approve")}
                        </button>
                        <button
                          type="button"
                          disabled={decideApprovalMutation.isPending}
                          onClick={() => {
                            void handleApprovalDecision({
                              runId: selectedAgentRunQuery.data.run_id,
                              approvalId: approval.approval_id,
                              status: "rejected",
                            });
                          }}
                          className="border-app-danger/25 bg-app-danger-soft text-app-danger rounded border px-2 py-0.5 text-xs font-semibold disabled:opacity-60"
                        >
                          {tc("reject")}
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              <ol className="space-y-1">
                {selectedAgentRunQuery.data.steps.map((step) => (
                  <li
                    key={step.step_id}
                    className="border-app-border rounded border px-2 py-1.5"
                  >
                    <p className="text-app-ink font-semibold">
                      {step.sequence}. {step.step_name}
                    </p>
                    <p className="text-app-ink-muted">
                      {step.status}
                      {step.duration_ms !== null
                        ? ` • ${step.duration_ms}ms`
                        : ""}
                    </p>
                  </li>
                ))}
              </ol>
              {decideApprovalMutation.isError && (
                <p className="border-app-danger/25 bg-app-danger-soft text-app-danger rounded border px-2 py-1.5">
                  {getApiErrorMessage(decideApprovalMutation.error)}
                </p>
              )}
            </div>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
