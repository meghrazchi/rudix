"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { RowList, TaskStatus } from "@/components/workspace/tasks/TaskParts";
import {
  decideAgentRunApproval,
  type AgentRunDetailResponse,
} from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

type Approval = AgentRunDetailResponse["approvals"][number];

function PendingApproval({
  approval,
  runId,
}: {
  approval: Approval;
  runId: string;
}) {
  const t = useTranslations("agentWorkspace.approval");
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");

  const decision = useMutation({
    mutationFn: (status: "approved" | "rejected") =>
      decideAgentRunApproval(runId, approval.approval_id, {
        status,
        reason: reason.trim() || null,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.agent.run(runId),
      });
    },
  });

  return (
    <div className="space-y-3 text-sm">
      {approval.request_summary ? (
        <p className="text-app-ink">{approval.request_summary}</p>
      ) : null}
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-48 flex-1">
          <Field hideLabel label={t("optionalReason")}>
            <Input
              value={reason}
              maxLength={600}
              placeholder={t("optionalReason")}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
        </div>
        <Button
          disabled={decision.isPending}
          onClick={() => decision.mutate("rejected")}
        >
          {t("reject")}
        </Button>
        <Button
          disabled={decision.isPending}
          onClick={() => decision.mutate("approved")}
        >
          {t("approve")}
        </Button>
      </div>
      {decision.isError ? (
        <p role="alert" className="text-app-danger">
          {getApiErrorMessage(decision.error)}
        </p>
      ) : null}
    </div>
  );
}

/** What the task waits for: approve or reject, with a reason if wanted. */
export function PendingApprovals({
  approvals,
  runId,
}: {
  approvals: Approval[];
  runId: string;
}) {
  const t = useTranslations("agentWorkspace.approval");
  if (approvals.length === 0) return null;
  return (
    <section className="border-app-border space-y-4 rounded-lg border p-4">
      <h3>
        <StatusText
          tone="warning"
          label={t("waiting", { count: approvals.length })}
        />
      </h3>
      {approvals.map((approval) => (
        <PendingApproval
          key={approval.approval_id}
          approval={approval}
          runId={runId}
        />
      ))}
    </section>
  );
}

/** Decisions made earlier in this task. */
export function ApprovalHistory({ approvals }: { approvals: Approval[] }) {
  const t = useTranslations("agentWorkspace.approval");
  if (approvals.length === 0) return null;
  return (
    <section>
      <h3 className="text-app-ink mb-2 font-medium">{t("history")}</h3>
      <RowList>
        {approvals.map((approval) => (
          <li key={approval.approval_id} className="py-2.5 text-sm">
            <TaskStatus status={approval.status} />
            {approval.request_summary ? (
              <p className="text-app-ink">{approval.request_summary}</p>
            ) : null}
            {approval.decision_reason ? (
              <p className="text-app-ink-muted">
                {t("reason")}: {approval.decision_reason}
              </p>
            ) : null}
          </li>
        ))}
      </RowList>
    </section>
  );
}
