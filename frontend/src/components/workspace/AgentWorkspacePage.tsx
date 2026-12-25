"use client";

import { useCallback, useMemo, useRef, useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { AgentApprovalQueuePanel } from "@/components/workspace/AgentApprovalQueuePanel";
import { AgentRunProgress } from "@/components/workspace/AgentRunProgress";
import { EffectivePolicyPanel } from "@/components/admin/agent-policy/EffectivePolicyPanel";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  cancelAgentRun,
  createAgentRun,
  decideAgentRunApproval,
  getAgentRun,
  listAgentRuns,
  type AgentRunDetailResponse,
  type AgentRunListItem,
  type AgentRuntimeMode,
} from "@/lib/api/agent";
import { useCollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { listAvailableConnectorConnections } from "@/lib/api/connectors";
import { listDocuments } from "@/lib/api/documents";
import {
  previewWorkflowPlan,
  type WorkflowPlanPreviewResponse,
  type WorkflowType,
} from "@/lib/api/workflow-planner";
import type { ChatSourceScopeRequest } from "@/lib/api/chat";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { SourceScopeSelector } from "@/components/chat/SourceScopeSelector";

// ── Constants ─────────────────────────────────────────────────────────────────

const POLL_INTERVAL_MS = 3_000;
const RUN_LIST_LIMIT = 20;

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

const WORKFLOW_MODE_OPTIONS = [
  { value: "auto" },
  { value: "answer" },
  { value: "summarize" },
  { value: "compare" },
] as const;

type WorkflowScopeMode =
  | "all"
  | "documents"
  | "collection"
  | "connectors"
  | "none";

const WORKFLOW_PRESETS: {
  workflowType: WorkflowType;
  mode: AgentRuntimeMode;
  rerank: boolean;
}[] = [
  {
    workflowType: "audit_evidence_pack",
    mode: "compare",
    rerank: true,
  },
  {
    workflowType: "policy_comparison",
    mode: "compare",
    rerank: true,
  },
  {
    workflowType: "contract_obligation_analysis",
    mode: "compare",
    rerank: true,
  },
  {
    workflowType: "onboarding_faq_preparation",
    mode: "summarize",
    rerank: false,
  },
  {
    workflowType: "connector_content_summarization",
    mode: "summarize",
    rerank: true,
  },
  {
    workflowType: "low_confidence_answer_investigation",
    mode: "answer",
    rerank: true,
  },
];

// ── Status helpers ─────────────────────────────────────────────────────────────

const STATUS_BADGE: Record<string, string> = {
  queued: "bg-app-warning-soft text-app-warning border-app-warning/25",
  running: "bg-app-accent-soft text-app-accent border-app-border",
  completed: "bg-app-success-soft text-app-success border-app-success/25",
  failed: "bg-app-danger-soft text-app-danger border-app-danger/25",
  cancelled: "bg-app-subtle text-app-ink border-app-border",
};

function StatusBadge({ status }: { status: string }) {
  const t = useTranslations("agentWorkspace");
  const cls =
    STATUS_BADGE[status] ?? "bg-app-subtle text-app-ink border-app-border";
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-semibold ${cls}`}
    >
      {t(`statuses.${status}`)}
    </span>
  );
}

function isTerminal(status: string): boolean {
  return TERMINAL_STATUSES.has(status);
}

function formatTs(value: string | null | undefined, locale: string): string {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString(locale);
  } catch {
    return value;
  }
}

function formatDurationMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes}m ${seconds}s`;
}

function formatCost(value: number | null | undefined): string {
  if (value == null) return "—";
  return `$${value.toFixed(6)}`;
}

// WORKFLOW_PRESETS has one entry for every WorkflowType.
function findWorkflowPreset(workflowType: WorkflowType) {
  return WORKFLOW_PRESETS.find(
    (preset) => preset.workflowType === workflowType,
  )!;
}

function safeObjectEntries(
  value: Record<string, unknown> | null | undefined,
): [string, string][] {
  if (!value || typeof value !== "object") return [];
  return Object.entries(value)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => [
      k,
      typeof v === "object" ? JSON.stringify(v) : String(v),
    ]);
}

function formatMoney(value: number): string {
  return `$${value.toFixed(2)}`;
}

function getWorkflowPresetIcon(workflowType: WorkflowType): string {
  switch (workflowType) {
    case "audit_evidence_pack":
      return "assignment_turned_in";
    case "policy_comparison":
      return "compare_arrows";
    case "contract_obligation_analysis":
      return "description";
    case "onboarding_faq_preparation":
      return "quiz";
    case "connector_content_summarization":
      return "hub";
    case "low_confidence_answer_investigation":
      return "verified";
  }
}

function getBudgetEstimate(
  objective: string,
  maxSteps: number,
  maxTotalCostUsd: number,
): { steps: number; costUsd: number } {
  const trimmed = objective.trim();
  const contentFactor = trimmed.length > 0 ? Math.ceil(trimmed.length / 80) : 4;
  const steps = Math.min(maxSteps, Math.max(4, contentFactor));
  const rawCost = Math.max(0.4, steps * 0.15);
  const costUsd = Math.min(maxTotalCostUsd, Math.round(rawCost * 100) / 100);
  return {
    steps,
    costUsd,
  };
}

// ── Sub-components ─────────────────────────────────────────────────────────────

function StepRow({ step }: { step: AgentRunDetailResponse["steps"][number] }) {
  const t = useTranslations("agentWorkspace");
  const [expanded, setExpanded] = useState(false);
  const hasInputs = Object.keys(step.inputs ?? {}).length > 0;
  const hasOutputs = Object.keys(step.outputs ?? {}).length > 0;

  return (
    <div className="border-app-border bg-app-surface rounded-lg border">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="hover:bg-app-subtle flex w-full items-start gap-3 p-3 text-start"
        aria-expanded={expanded}
      >
        <span className="mt-0.5 shrink-0">
          {step.status === "completed" ? (
            <span className="material-symbols-outlined text-app-success text-[18px]">
              check_circle
            </span>
          ) : step.status === "failed" ? (
            <span className="material-symbols-outlined text-app-danger text-[18px]">
              error
            </span>
          ) : step.status === "running" ? (
            <span className="material-symbols-outlined text-app-accent animate-spin text-[18px]">
              progress_activity
            </span>
          ) : (
            <span className="material-symbols-outlined text-app-ink-subtle text-[18px]">
              radio_button_unchecked
            </span>
          )}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-app-ink text-sm font-semibold">
              {step.step_name}
            </span>
            <StatusBadge status={step.status} />
            {step.duration_ms != null && (
              <span className="text-app-ink-muted text-xs">
                {formatDurationMs(step.duration_ms)}
              </span>
            )}
          </div>
          {step.error_message && (
            <p className="text-app-danger mt-1 text-xs">{step.error_message}</p>
          )}
        </div>
        <span className="material-symbols-outlined text-app-ink-subtle shrink-0 text-[16px]">
          {expanded ? "expand_less" : "expand_more"}
        </span>
      </button>

      {expanded && (hasInputs || hasOutputs) && (
        <div className="border-app-border border-t px-3 pt-2 pb-3">
          {hasInputs && (
            <div className="mb-2">
              <p className="text-app-ink-subtle mb-1 text-xs font-semibold">
                {t("inputs")}
              </p>
              <div className="space-y-0.5">
                {safeObjectEntries(step.inputs).map(([k, v]) => (
                  <div
                    key={k}
                    className="text-app-ink flex gap-2 font-mono text-xs"
                  >
                    <span className="text-app-ink-subtle shrink-0">{k}:</span>
                    <span className="min-w-0 break-all">{v}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
          {hasOutputs && (
            <div>
              <p className="text-app-ink-subtle mb-1 text-xs font-semibold">
                {t("outputs")}
              </p>
              <div className="space-y-0.5">
                {safeObjectEntries(step.outputs).map(([k, v]) => (
                  <div
                    key={k}
                    className="text-app-ink flex gap-2 font-mono text-xs"
                  >
                    <span className="text-app-ink-subtle shrink-0">{k}:</span>
                    <span className="min-w-0 break-all">{v}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ToolCallRow({
  toolCall,
}: {
  toolCall: AgentRunDetailResponse["tool_calls"][number];
}) {
  const t = useTranslations("agentWorkspace");
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="border-app-border bg-app-surface rounded-lg border text-sm">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="hover:bg-app-subtle flex w-full items-center gap-2 p-3 text-start"
        aria-expanded={expanded}
      >
        <span className="material-symbols-outlined text-app-ink-muted shrink-0 text-[16px]">
          build
        </span>
        <span className="text-app-ink flex-1 truncate font-mono text-xs font-semibold">
          {toolCall.tool_name}
        </span>
        <StatusBadge status={toolCall.status} />
        {toolCall.latency_ms != null && (
          <span className="text-app-ink-muted text-xs">
            {formatDurationMs(toolCall.latency_ms)}
          </span>
        )}
        <span className="material-symbols-outlined text-app-ink-subtle shrink-0 text-[16px]">
          {expanded ? "expand_less" : "expand_more"}
        </span>
      </button>
      {expanded && (
        <div className="border-app-border space-y-2 border-t px-3 pt-2 pb-3">
          <div className="text-app-ink-muted flex flex-wrap gap-3 text-xs">
            <span>
              {t("surface")}:{" "}
              <span className="text-app-ink font-semibold">
                {toolCall.surface}
              </span>
            </span>
            <span>
              {t("effect")}:{" "}
              <span className="text-app-ink font-semibold">
                {toolCall.effect_policy}
              </span>
            </span>
            {toolCall.input_size_bytes != null && (
              <span>
                {t("inputShort")}:{" "}
                <span className="text-app-ink font-semibold">
                  {toolCall.input_size_bytes}B
                </span>
              </span>
            )}
            {toolCall.output_size_bytes != null && (
              <span>
                {t("outputShort")}:{" "}
                <span className="text-app-ink font-semibold">
                  {toolCall.output_size_bytes}B
                </span>
              </span>
            )}
          </div>
          {Object.keys(toolCall.output ?? {}).length > 0 && (
            <div>
              <p className="text-app-ink-subtle mb-1 text-xs font-semibold">
                {t("outputs")}
              </p>
              <div className="space-y-0.5">
                {safeObjectEntries(toolCall.output).map(([k, v]) => (
                  <div
                    key={k}
                    className="text-app-ink flex gap-2 font-mono text-xs"
                  >
                    <span className="text-app-ink-subtle shrink-0">{k}:</span>
                    <span className="min-w-0 break-all">{v}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
          {Object.keys(toolCall.error ?? {}).length > 0 && (
            <div>
              <p className="text-app-danger mb-1 text-xs font-semibold">
                {t("error")}
              </p>
              <div className="space-y-0.5">
                {safeObjectEntries(toolCall.error).map(([k, v]) => (
                  <div
                    key={k}
                    className="text-app-danger flex gap-2 font-mono text-xs"
                  >
                    <span className="shrink-0 opacity-70">{k}:</span>
                    <span className="min-w-0 break-all">{v}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ApprovalRow({
  approval,
  runId,
  onDecided,
}: {
  approval: AgentRunDetailResponse["approvals"][number];
  runId: string;
  // Only pending approvals can be decided; history rows pass nothing.
  onDecided?: () => void;
}) {
  const t = useTranslations("agentWorkspace");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  const decideMutation = useMutation({
    mutationFn: ({ decision }: { decision: "approved" | "rejected" }) =>
      decideAgentRunApproval(runId, approval.approval_id, {
        status: decision,
        reason: reason.trim() || null,
      }),
    onSuccess: () => {
      setError(null);
      onDecided?.();
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  const isPending = approval.status === "pending";

  return (
    <div className="border-app-warning/25 bg-app-warning-soft rounded-lg border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="material-symbols-outlined text-app-warning text-[18px]">
          pending_actions
        </span>
        <span className="text-app-ink text-sm font-semibold">
          {t("approval.required")}
        </span>
        <StatusBadge status={approval.status} />
      </div>
      {approval.request_summary && (
        <p className="text-app-ink mt-1 text-xs">{approval.request_summary}</p>
      )}
      {isPending && (
        <div className="mt-2 space-y-2">
          <input
            type="text"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder={t("approval.optionalReason")}
            maxLength={600}
            className="border-app-border-control focus:border-app-accent focus:ring-app-accent w-full rounded border px-2 py-1 text-sm outline-none focus:ring-1"
          />
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => decideMutation.mutate({ decision: "approved" })}
              disabled={decideMutation.isPending}
              className="bg-app-success text-app-on-accent hover:bg-app-success rounded px-3 py-1 text-xs font-semibold disabled:opacity-60"
            >
              {t("approval.approve")}
            </button>
            <button
              type="button"
              onClick={() => decideMutation.mutate({ decision: "rejected" })}
              disabled={decideMutation.isPending}
              className="border-app-border text-app-ink hover:bg-app-subtle rounded border px-3 py-1 text-xs font-semibold disabled:opacity-60"
            >
              {t("approval.reject")}
            </button>
          </div>
          {error && <p className="text-app-danger text-xs">{error}</p>}
        </div>
      )}
      {!isPending && approval.decision_reason && (
        <p className="text-app-ink-muted mt-1 text-xs">
          {t("approval.reason")}: {approval.decision_reason}
        </p>
      )}
    </div>
  );
}

// ── Run detail pane ────────────────────────────────────────────────────────────

function RunDetailPane({ runId }: { runId: string }) {
  const t = useTranslations("agentWorkspace");
  const locale = useLocale();
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<"reasoning" | "tools" | "policy">(
    "reasoning",
  );

  // Step progress has no realtime event (only run-level status): keep polling.
  const runInterval = useRealtimeAwareInterval(
    (query: { state: { data?: { status: string } } }) => {
      const data = query.state.data;
      if (!data) return POLL_INTERVAL_MS;
      return isTerminal(data.status) ? false : POLL_INTERVAL_MS;
    },
    { covered: false },
  );
  const runQuery = useQuery({
    queryKey: queryKeys.agent.run(runId),
    queryFn: () => getAgentRun(runId),
    refetchInterval: runInterval,
    refetchIntervalInBackground: false,
  });

  const cancelMutation = useMutation({
    mutationFn: () => cancelAgentRun(runId),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "agent.run.cancel");
      await queryClient.invalidateQueries({
        queryKey: queryKeys.agent.run(runId),
      });
    },
  });

  const run = runQuery.data;

  if (runQuery.isLoading) {
    return <LoadingState title={t("loadingRun")} />;
  }

  if (runQuery.isError) {
    return (
      <ErrorState
        error={runQuery.error}
        onRetry={() => void runQuery.refetch()}
      />
    );
  }

  if (!run) return null;

  const pendingApprovals = run.approvals.filter((a) => a.status === "pending");
  const historicalApprovals = run.approvals.filter(
    (a) => a.status !== "pending",
  );
  const canCancel = !isTerminal(run.status);
  const completedAnswer = run.status === "completed";
  const outcome = (run.outcome ?? {}) as Record<string, unknown>;
  const answer = typeof outcome.answer === "string" ? outcome.answer : null;
  const citations = Array.isArray(outcome.citations) ? outcome.citations : [];
  const confidence = (outcome.confidence ?? {}) as Record<string, unknown>;
  const notFound = outcome.not_found === true;

  return (
    <div className="space-y-4">
      <div className="border-app-border flex flex-wrap items-start justify-between gap-3 border-b pb-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={run.status} />
            {!isTerminal(run.status) && (
              <span className="material-symbols-outlined text-app-accent animate-spin text-[16px]">
                progress_activity
              </span>
            )}
            {run.trace_request_id && (
              <span className="border-app-border bg-app-surface text-app-ink-muted rounded-md border px-2 py-0.5 font-mono text-xs font-semibold">
                Trace {run.trace_request_id.slice(0, 12)}…
              </span>
            )}
          </div>
          <h2 className="text-app-ink mt-2 text-[22px] font-semibold tracking-tight">
            {run.objective ?? t("untitledRun")}
          </h2>
          {run.objective && (
            <p className="text-app-ink-muted mt-1 max-w-3xl text-sm leading-6">
              {run.objective}
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Link
            href={`/workspace/agent/${encodeURIComponent(runId)}/trace`}
            className="border-app-border bg-app-surface text-app-accent hover:bg-app-subtle flex items-center gap-1 rounded-md border px-3 py-1.5 text-xs font-semibold"
          >
            <span className="material-symbols-outlined text-[14px]">
              timeline
            </span>
            {t("viewTrace")}
          </Link>
          {canCancel && (
            <button
              type="button"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
              className="border-app-border bg-app-surface text-app-ink hover:bg-app-subtle rounded-md border px-3 py-1.5 text-xs font-semibold disabled:opacity-60"
            >
              {cancelMutation.isPending ? t("cancelling") : t("cancelRun")}
            </button>
          )}
        </div>
      </div>

      {cancelMutation.isError && (
        <p className="text-app-danger text-xs">
          {getApiErrorMessage(cancelMutation.error)}
        </p>
      )}

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        <div className="border-app-border bg-app-surface rounded-lg border px-4 py-3">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("steps")}
          </p>
          <p className="text-app-ink mt-1 text-lg font-semibold">
            {run.steps.length}
          </p>
        </div>
        <div className="border-app-border bg-app-surface rounded-lg border px-4 py-3">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("toolCalls")}
          </p>
          <p className="text-app-ink mt-1 text-lg font-semibold">
            {run.tool_calls.length}
          </p>
        </div>
        <div className="border-app-border bg-app-surface rounded-lg border px-4 py-3">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("cost")}
          </p>
          <p className="text-app-ink mt-1 text-lg font-semibold">
            {formatCost(run.total_cost_usd ? Number(run.total_cost_usd) : null)}
          </p>
        </div>
        <div className="border-app-border bg-app-surface rounded-lg border px-4 py-3">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("started")}
          </p>
          <p className="text-app-ink mt-1 text-sm font-semibold">
            {formatTs(run.started_at, locale)}
          </p>
        </div>
      </div>

      {/* Pending approvals */}
      {pendingApprovals.length > 0 && (
        <section>
          <div className="border-app-warning/25 bg-app-warning-soft rounded-lg border p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-app-warning text-[18px]">
                  verified_user
                </span>
                <div>
                  <p className="text-app-warning text-sm font-semibold">
                    {t("approval.humanRequired")}
                  </p>
                  <p className="text-app-warning text-xs">
                    {t("approval.waiting", { count: pendingApprovals.length })}
                  </p>
                </div>
              </div>
            </div>
            <div className="mt-3 space-y-2">
              {pendingApprovals.map((a) => (
                <ApprovalRow
                  key={a.approval_id}
                  approval={a}
                  runId={runId}
                  onDecided={() =>
                    void queryClient.invalidateQueries({
                      queryKey: queryKeys.agent.run(runId),
                    })
                  }
                />
              ))}
            </div>
          </div>
        </section>
      )}

      {/* Error */}
      {run.status === "failed" && run.error_message && (
        <div
          role="alert"
          className="border-app-danger/25 bg-app-danger-soft rounded-lg border p-3"
        >
          <p className="text-app-danger text-sm font-semibold">
            {t("runFailed")}
          </p>
          <p className="text-app-danger mt-1 text-xs">{run.error_message}</p>
          {run.trace_request_id && (
            <p className="text-app-danger mt-2 font-mono text-xs">
              {t("traceId")}: {run.trace_request_id}
            </p>
          )}
        </div>
      )}

      <div className="border-app-border flex flex-wrap items-center gap-2 border-b pb-1">
        <button
          type="button"
          onClick={() => setActiveTab("reasoning")}
          className={`rounded-t-lg px-4 py-2 text-sm font-semibold transition-colors ${
            activeTab === "reasoning"
              ? "border-app-accent bg-app-surface text-app-accent border border-b-0"
              : "text-app-ink-muted hover:text-app-ink"
          }`}
        >
          {t("reasoningTimeline")}
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("tools")}
          className={`rounded-t-lg px-4 py-2 text-sm font-semibold transition-colors ${
            activeTab === "tools"
              ? "border-app-accent bg-app-surface text-app-accent border border-b-0"
              : "text-app-ink-muted hover:text-app-ink"
          }`}
        >
          {t("toolCallLog")}
          <span className="bg-app-accent-soft text-app-accent ms-2 rounded-md px-2 py-0.5 text-xs font-semibold">
            {run.tool_calls.length}
          </span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("policy")}
          className={`rounded-t-lg px-4 py-2 text-sm font-semibold transition-colors ${
            activeTab === "policy"
              ? "border-app-accent bg-app-surface text-app-accent border border-b-0"
              : "text-app-ink-muted hover:text-app-ink"
          }`}
        >
          {t("effectivePolicy")}
        </button>
      </div>

      {activeTab === "reasoning" ? (
        <section className="space-y-4">
          <AgentRunProgress run={run} />
          <div className="border-app-border bg-app-surface rounded-lg border p-4">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-app-ink-subtle text-xs font-semibold">
                {t("finalAnswer")}
              </h3>
              {completedAnswer && (
                <span className="text-app-ink-muted text-xs">
                  {notFound ? t("noResponse") : t("statuses.completed")}
                </span>
              )}
            </div>
            {notFound ? (
              <EmptyState
                title={t("noAnswer.title")}
                description={t("noAnswer.description")}
                compact
              />
            ) : answer ? (
              <div className="mt-3">
                <p className="text-app-ink text-sm leading-6 whitespace-pre-wrap">
                  {answer}
                </p>
                {Object.keys(confidence).length > 0 && (
                  <div className="text-app-ink-muted mt-3 flex flex-wrap gap-3 text-xs">
                    {safeObjectEntries(confidence).map(([k, v]) => (
                      <span key={k}>
                        {k}:{" "}
                        <span className="text-app-ink font-semibold">{v}</span>
                      </span>
                    ))}
                  </div>
                )}
                {citations.length > 0 && (
                  <div className="mt-4">
                    <p className="text-app-ink-subtle mb-2 text-xs font-semibold">
                      {t("citations", { count: citations.length })}
                    </p>
                    <ol className="space-y-2">
                      {citations.map((c, i) => {
                        const citation = c as Record<string, unknown>;
                        const title =
                          typeof citation.title === "string"
                            ? citation.title
                            : typeof citation.document_id === "string"
                              ? citation.document_id
                              : t("source", { number: i + 1 });
                        const snippet =
                          typeof citation.snippet === "string"
                            ? citation.snippet
                            : null;
                        return (
                          <li key={i} className="flex gap-2">
                            <span className="text-app-ink-subtle shrink-0 text-xs font-semibold">
                              [{i + 1}]
                            </span>
                            <div className="min-w-0">
                              <p className="text-app-ink text-xs font-semibold">
                                {title}
                              </p>
                              {snippet && (
                                <p className="text-app-ink-muted mt-0.5 line-clamp-2 text-xs">
                                  {snippet}
                                </p>
                              )}
                            </div>
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                )}
              </div>
            ) : null}
          </div>

          {run.steps.length > 0 && (
            <div>
              <h3 className="text-app-ink-subtle mb-2 text-xs font-semibold">
                {t("reasoningTimeline")}
              </h3>
              <div className="space-y-1.5">
                {run.steps.map((step) => (
                  <StepRow key={step.step_id} step={step} />
                ))}
              </div>
            </div>
          )}
        </section>
      ) : activeTab === "tools" ? (
        <section>
          <h3 className="text-app-ink-subtle mb-2 text-xs font-semibold">
            {t("toolCallLog")}
          </h3>
          {run.tool_calls.length > 0 ? (
            <div className="space-y-1.5">
              {run.tool_calls.map((tc) => (
                <ToolCallRow key={tc.tool_call_id} toolCall={tc} />
              ))}
            </div>
          ) : (
            <EmptyState
              title={t("noTools.title")}
              description={t("noTools.description")}
              compact
            />
          )}
        </section>
      ) : (
        <section>
          <h3 className="text-app-ink-subtle mb-2 text-xs font-semibold">
            {t("effectivePolicy")}
          </h3>
          <EffectivePolicyPanel runId={runId} />
        </section>
      )}

      {/* All approvals (for audit view) */}
      {historicalApprovals.length > 0 && (
        <section>
          <h3 className="text-app-ink-subtle mb-2 text-xs font-semibold">
            {t("approval.history")}
          </h3>
          <div className="space-y-1.5">
            {historicalApprovals.map((a) => (
              <ApprovalRow key={a.approval_id} approval={a} runId={runId} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

// ── Run list sidebar ───────────────────────────────────────────────────────────

function RunListItem({
  run,
  isSelected,
  onSelect,
}: {
  run: AgentRunListItem;
  isSelected: boolean;
  onSelect: () => void;
}) {
  const t = useTranslations("agentWorkspace");
  const locale = useLocale();
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full rounded-lg border p-3 text-start transition-colors ${
        isSelected
          ? "border-app-accent bg-app-subtle"
          : "border-app-border bg-app-surface hover:border-app-border-control hover:bg-app-subtle"
      }`}
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-app-ink truncate text-xs font-semibold">
            {run.objective ?? t("untitledRun")}
          </p>
          <p className="text-app-ink-subtle mt-0.5 text-xs">
            {formatTs(run.created_at, locale)}
          </p>
        </div>
        <StatusBadge status={run.status} />
      </div>
      {run.error_message && (
        <p className="text-app-danger mt-1 truncate text-xs">
          {run.error_message}
        </p>
      )}
    </button>
  );
}

// ── New run form ───────────────────────────────────────────────────────────────

type NewRunFormProps = {
  onRunCreated: (runId: string) => void;
};

function NewRunForm({ onRunCreated }: NewRunFormProps) {
  const t = useTranslations("agentWorkspace");
  const [workflowType, setWorkflowType] = useState<WorkflowType>(
    "audit_evidence_pack",
  );
  const [objective, setObjective] = useState("");
  const [scopeMode, setScopeMode] = useState<WorkflowScopeMode>("all");
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [selectedCollectionIds, setSelectedCollectionIds] = useState<string[]>(
    [],
  );
  const [selectedConnectorIds, setSelectedConnectorIds] = useState<string[]>(
    [],
  );
  const [selectedProviderSourceIds, setSelectedProviderSourceIds] = useState<
    string[]
  >([]);
  const [mode, setMode] = useState<AgentRuntimeMode>("compare");
  const [maxSteps, setMaxSteps] = useState(12);
  const [maxToolCalls, setMaxToolCalls] = useState(30);
  const [maxTotalCostUsd, setMaxTotalCostUsd] = useState(2.5);
  const [presetMenuOpen, setPresetMenuOpen] = useState(false);
  const [preview, setPreview] = useState<WorkflowPlanPreviewResponse | null>(
    null,
  );
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [executionError, setExecutionError] = useState<string | null>(null);

  const preset = findWorkflowPreset(workflowType);
  const presetLabel = t(`presets.${workflowType}.label`);
  const presetDescription = t(`presets.${workflowType}.description`);
  const presetObjective = t(`presets.${workflowType}.objective`);
  const indexedDocumentsQuery = useQuery({
    queryKey: queryKeys.documents.list({
      status: "indexed",
      limit: 30,
      offset: 0,
      sort_by: "updated_at",
      sort_order: "desc",
    }),
    queryFn: () =>
      listDocuments({
        status: "indexed",
        limit: 30,
        offset: 0,
        sort_by: "updated_at",
        sort_order: "desc",
      }),
  });
  // Server-side name search with load more instead of one 200-row page.
  const collectionsSearch = useCollectionSearchList({
    scope: "workspace-workflow-scope",
  });
  const collectionsQuery = collectionsSearch.query;
  const connectorConnectionsQuery = useQuery({
    queryKey: [...queryKeys.connectorConnections, "workspace-workflow-scope"],
    queryFn: () => listAvailableConnectorConnections(),
  });
  const indexedDocuments = useMemo(
    () => indexedDocumentsQuery.data?.items ?? [],
    [indexedDocumentsQuery.data?.items],
  );
  const collections = collectionsSearch.items;
  const connectorConnections = useMemo(
    () => connectorConnectionsQuery.data?.items ?? [],
    [connectorConnectionsQuery.data?.items],
  );
  const budgetEstimate = getBudgetEstimate(
    objective || presetObjective,
    maxSteps,
    maxTotalCostUsd,
  );

  const scopeSummary = useMemo(() => {
    const connectorCount =
      selectedConnectorIds.length + selectedProviderSourceIds.length;
    if (scopeMode === "none") return t("scope.noRag");
    if (scopeMode === "documents" && selectedDocumentIds.length > 0)
      return t("scope.selectedDocuments", {
        count: selectedDocumentIds.length,
      });
    if (scopeMode === "collection" && selectedCollectionIds.length > 0)
      return t("scope.selectedCollections", {
        count: selectedCollectionIds.length,
      });
    if (scopeMode === "connectors" && connectorCount > 0)
      return t("scope.selectedConnectors", { count: connectorCount });
    if (scopeMode === "collection") return t("scope.collections");
    if (scopeMode === "connectors") return t("scope.connectors");
    return t("scope.allDocuments");
  }, [
    scopeMode,
    selectedCollectionIds.length,
    selectedConnectorIds.length,
    selectedProviderSourceIds.length,
    selectedDocumentIds.length,
    t,
  ]);

  const buildSourceScopePayload = (): ChatSourceScopeRequest | null => {
    if (scopeMode === "none") {
      return null;
    }
    if (scopeMode === "collection" && selectedCollectionIds.length > 0) {
      return {
        mode: "collections",
        collection_ids: selectedCollectionIds,
      };
    }
    if (
      scopeMode === "connectors" &&
      (selectedConnectorIds.length > 0 || selectedProviderSourceIds.length > 0)
    ) {
      return {
        mode: "connector_sources",
        connection_ids: selectedConnectorIds,
        provider_source_ids: selectedProviderSourceIds,
      };
    }
    return null;
  };

  const buildRequest = () => ({
    objective: objective.trim() || presetObjective,
    mode,
    question: objective.trim() || presetObjective,
    document_query: objective.trim() || presetObjective,
    document_ids:
      scopeMode === "documents" && selectedDocumentIds.length > 0
        ? selectedDocumentIds
        : undefined,
    source_scope: buildSourceScopePayload() ?? undefined,
    rerank: preset.rerank,
    budget: {
      max_steps: maxSteps,
      max_tool_calls: maxToolCalls,
      max_total_cost_usd: maxTotalCostUsd,
    },
  });

  const previewMutation = useMutation({
    mutationFn: () =>
      previewWorkflowPlan({
        workflow_type: workflowType,
        request: buildRequest(),
      }),
    onSuccess: (data) => {
      setPreview(data);
      setPreviewError(null);
      setExecutionError(null);
    },
    onError: (err) => setPreviewError(getApiErrorMessage(err)),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      createAgentRun({
        agentic_mode: true,
        request: preview?.request ?? buildRequest(),
      }),
    onSuccess: (data) => {
      setObjective("");
      setPreview(null);
      setPreviewError(null);
      setExecutionError(null);
      onRunCreated(data.run.run_id);
    },
    onError: (err) => setExecutionError(getApiErrorMessage(err)),
  });

  const canPreview =
    (objective.trim().length >= 3 || Boolean(preview?.request.objective)) &&
    !previewMutation.isPending;
  const canExecute = Boolean(preview) && !createMutation.isPending;

  return (
    <div className="space-y-4">
      <div className="border-app-border bg-app-surface rounded-lg border p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-app-ink-subtle text-xs font-semibold">
              {t("builder.knowledgeSource")}
            </p>
            <p className="text-app-ink mt-1 text-sm font-semibold">
              {t("scope.allDocuments")}
            </p>
            <p className="text-app-ink-muted text-xs">
              {t("builder.organizationScope")}
            </p>
          </div>
          <span className="material-symbols-outlined text-app-accent">
            database
          </span>
        </div>
      </div>

      <SourceScopeSelector
        triggerLabel={scopeSummary}
        labels={{
          triggerAriaLabel: t("scope.selectScope"),
          scopeAllDocuments: t("scope.allDocuments"),
          scopeCollection: t("scope.collection"),
          scopeConnectors: t("scope.connectors"),
          scopeNoRag: t("scope.noRag"),
          selectDocuments: t("scope.files"),
          documentSearchPlaceholder: t("scope.searchDocuments"),
          selectCollections: t("scope.collections"),
          selectConnectors: t("scope.connectors"),
          loadingDocuments: t("scope.loadingDocuments"),
          loadingCollections: t("scope.loadingCollections"),
          loadingConnectors: t("scope.loadingConnectors"),
          noDocumentsAvailable: t("scope.noDocuments"),
          noDocumentsMatch: t("scope.noDocuments"),
          noCollections: t("scope.noCollections"),
          noConnectors: t("scope.noConnectors"),
          documentSelected: t("scope.selected"),
          documentSelect: t("scope.select"),
          allDocumentsHint: t("scope.allHint"),
          cancel: t("cancel"),
          apply: t("apply"),
        }}
        scopeMode={scopeMode}
        onScopeModeChange={(nextScopeMode) => {
          setScopeMode(nextScopeMode);
          setPreview(null);
          setPreviewError(null);
          setExecutionError(null);
          if (nextScopeMode !== "documents") {
            setSelectedDocumentIds([]);
          }
          if (nextScopeMode !== "collection") {
            setSelectedCollectionIds([]);
          }
          if (nextScopeMode !== "connectors") {
            setSelectedConnectorIds([]);
            setSelectedProviderSourceIds([]);
          }
        }}
        selectedCollectionIds={selectedCollectionIds}
        selectedConnectorConnectionIds={selectedConnectorIds}
        selectedProviderSourceIds={selectedProviderSourceIds}
        selectedDocumentIds={selectedDocumentIds}
        collections={collections}
        connectorConnections={connectorConnections}
        indexedDocuments={indexedDocuments}
        isCollectionsLoading={collectionsQuery.isLoading}
        onCollectionSearchQueryChange={collectionsSearch.setSearch}
        collectionsPaging={{
          total: collectionsSearch.total,
          hasMore: collectionsSearch.hasMore,
          isLoadingMore: collectionsSearch.isLoadingMore,
          onLoadMore: collectionsSearch.loadMore,
        }}
        isConnectorsLoading={connectorConnectionsQuery.isLoading}
        isDocumentsLoading={indexedDocumentsQuery.isLoading}
        onToggleCollection={(collectionId) => {
          setSelectedCollectionIds((previous) =>
            previous.includes(collectionId)
              ? previous.filter((id) => id !== collectionId)
              : [...previous, collectionId],
          );
          setPreview(null);
          setPreviewError(null);
          setExecutionError(null);
        }}
        onToggleConnectorConnection={(connectionId) => {
          setSelectedConnectorIds((previous) =>
            previous.includes(connectionId)
              ? previous.filter((id) => id !== connectionId)
              : [...previous, connectionId],
          );
          setPreview(null);
          setPreviewError(null);
          setExecutionError(null);
        }}
        onToggleProviderSource={(providerSourceId) => {
          setSelectedProviderSourceIds((previous) =>
            previous.includes(providerSourceId)
              ? previous.filter((id) => id !== providerSourceId)
              : [...previous, providerSourceId],
          );
          setPreview(null);
          setPreviewError(null);
          setExecutionError(null);
        }}
        onToggleDocument={(documentId) => {
          setSelectedDocumentIds((previous) =>
            previous.includes(documentId)
              ? previous.filter((id) => id !== documentId)
              : [...previous, documentId],
          );
          setPreview(null);
          setPreviewError(null);
          setExecutionError(null);
        }}
      />

      <div className="relative">
        <p className="text-app-ink-subtle mb-1 text-xs font-semibold">
          {t("builder.workflowPreset")}
        </p>
        <button
          type="button"
          onClick={() => setPresetMenuOpen((value) => !value)}
          className={`flex w-full items-center justify-between rounded-t-2xl border px-4 py-3 text-start transition-colors ${
            presetMenuOpen
              ? "border-app-accent bg-app-surface"
              : "border-app-border bg-app-surface hover:border-app-accent/50"
          }`}
        >
          <div className="flex min-w-0 items-center gap-3">
            <span className="material-symbols-outlined text-app-accent">
              {getWorkflowPresetIcon(workflowType)}
            </span>
            <div className="min-w-0">
              <p className="text-app-ink truncate text-sm font-semibold">
                {presetLabel}
              </p>
              <p className="text-app-ink-muted truncate text-xs">
                {presetDescription}
              </p>
            </div>
          </div>
          <span
            className={`material-symbols-outlined text-app-accent transition-transform ${
              presetMenuOpen ? "rotate-180" : ""
            }`}
          >
            expand_more
          </span>
        </button>
        {presetMenuOpen && (
          <div className="border-app-border bg-app-surface absolute start-0 top-full z-20 w-full rounded-b-2xl border-x border-b p-2 shadow-lg">
            <div className="space-y-1">
              {WORKFLOW_PRESETS.map((workflow) => {
                const active = workflow.workflowType === workflowType;
                return (
                  <button
                    key={workflow.workflowType}
                    type="button"
                    onClick={() => {
                      setWorkflowType(workflow.workflowType);
                      setMode(workflow.mode);
                      setObjective(
                        t(`presets.${workflow.workflowType}.objective`),
                      );
                      setPreview(null);
                      setPreviewError(null);
                      setExecutionError(null);
                      setPresetMenuOpen(false);
                    }}
                    className={`flex w-full items-start gap-3 rounded-lg p-2 text-start transition-colors ${
                      active ? "bg-app-subtle" : "hover:bg-app-subtle"
                    }`}
                  >
                    <span
                      className={`material-symbols-outlined mt-0.5 text-[18px] ${
                        active ? "text-app-accent" : "text-app-ink-muted"
                      }`}
                    >
                      {getWorkflowPresetIcon(workflow.workflowType)}
                    </span>
                    <div className="min-w-0">
                      <p
                        className={`text-xs font-semibold ${
                          active ? "text-app-accent" : "text-app-ink"
                        }`}
                      >
                        {t(`presets.${workflow.workflowType}.label`)}
                      </p>
                      <p className="text-app-ink-muted text-xs leading-4">
                        {t(`presets.${workflow.workflowType}.description`)}
                      </p>
                    </div>
                    <span className="text-app-ink-muted ms-auto text-xs font-semibold">
                      {t(`modes.${workflow.mode}.label`)}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      <div>
        <label
          htmlFor="agent-objective"
          className="text-app-ink-subtle mb-1 block text-xs font-semibold"
        >
          {t("builder.objective")}
        </label>
        <textarea
          id="agent-objective"
          value={objective}
          onChange={(e) => {
            setObjective(e.target.value);
            setPreview(null);
            setPreviewError(null);
            setExecutionError(null);
          }}
          rows={4}
          maxLength={4000}
          placeholder={t("builder.objectivePlaceholder")}
          className="border-app-border-control bg-app-surface text-app-ink placeholder:text-app-ink-subtle focus:border-app-accent focus:ring-app-accent w-full resize-none rounded-lg border px-4 py-3 text-sm outline-none focus:ring-1"
        />
        <p className="text-app-ink-subtle mt-1 text-end text-xs">
          {objective.length}/4000
        </p>
      </div>

      <div>
        <p className="text-app-ink-subtle mb-1 text-xs font-semibold">
          {t("builder.executionMode")}
        </p>
        <div className="border-app-border bg-app-surface grid grid-cols-2 gap-1 rounded-lg border p-1 sm:grid-cols-4">
          {WORKFLOW_MODE_OPTIONS.map((m) => (
            <button
              key={m.value}
              type="button"
              onClick={() => {
                setMode(m.value);
                setPreview(null);
                setPreviewError(null);
                setExecutionError(null);
              }}
              title={t(`modes.${m.value}.description`)}
              className={`flex min-h-12 items-center justify-center rounded-md px-2 py-1.5 text-center text-xs font-semibold transition-colors ${
                mode === m.value
                  ? "bg-app-accent text-app-on-accent"
                  : "text-app-ink-muted hover:bg-app-surface hover:text-app-ink"
              }`}
            >
              <span>{t(`modes.${m.value}.label`)}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="border-app-border bg-app-surface rounded-lg border p-4">
        <div className="mb-3 flex items-center justify-between">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("builder.budgetControls")}
          </p>
          <span className="text-app-ink-muted text-xs font-semibold">
            {t("builder.softCaps")}
          </span>
        </div>
        <div className="space-y-4">
          <div>
            <div className="text-app-ink-muted mb-1 flex items-center justify-between text-xs">
              <span>{t("builder.maxSteps")}</span>
              <span className="text-app-accent font-semibold">{maxSteps}</span>
            </div>
            <input
              type="range"
              min={1}
              max={50}
              value={maxSteps}
              onChange={(e) => {
                setMaxSteps(Number(e.target.value));
                setPreview(null);
                setPreviewError(null);
                setExecutionError(null);
              }}
              className="accent-app-accent w-full"
            />
          </div>
          <div>
            <div className="text-app-ink-muted mb-1 flex items-center justify-between text-xs">
              <span>{t("builder.maxToolCalls")}</span>
              <span className="text-app-accent font-semibold">
                {maxToolCalls}
              </span>
            </div>
            <input
              type="range"
              min={1}
              max={100}
              value={maxToolCalls}
              onChange={(e) => {
                setMaxToolCalls(Number(e.target.value));
                setPreview(null);
                setPreviewError(null);
                setExecutionError(null);
              }}
              className="accent-app-accent w-full"
            />
          </div>
          <div>
            <div className="text-app-ink-muted mb-1 flex items-center justify-between text-xs">
              <span>{t("builder.maxCost")}</span>
              <span className="text-app-accent font-semibold">
                {formatMoney(maxTotalCostUsd)}
              </span>
            </div>
            <input
              type="range"
              min={0.5}
              max={10}
              step={0.5}
              value={maxTotalCostUsd}
              onChange={(e) => {
                setMaxTotalCostUsd(Number(e.target.value));
                setPreview(null);
                setPreviewError(null);
                setExecutionError(null);
              }}
              className="accent-app-accent w-full"
            />
          </div>
          <div className="border-app-border bg-app-surface rounded-lg border p-3">
            <div className="text-app-accent mb-1 flex items-center gap-2 text-xs font-semibold">
              <span className="material-symbols-outlined text-[14px]">
                info
              </span>
              {t("builder.estimate")}
            </div>
            <p className="text-app-ink-muted text-xs leading-5">
              {t("builder.estimateSummary", {
                steps: budgetEstimate.steps,
                cost: formatMoney(budgetEstimate.costUsd),
              })}
            </p>
          </div>
        </div>
      </div>

      {preview ? (
        <section className="border-app-success/25 bg-app-success-soft rounded-lg border p-4 sm:p-5">
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
            <div className="min-w-0">
              <p className="text-app-success text-xs font-semibold">
                {t("builder.planPreview")}
              </p>
              <p className="text-app-success mt-1 text-sm font-semibold sm:text-base">
                {preview.workflow_type
                  ? t(`presets.${preview.workflow_type}.label`)
                  : presetLabel}
              </p>
            </div>
            <div className="bg-app-success-soft text-app-success inline-flex w-fit max-w-full items-center rounded-md px-2.5 py-1 text-xs font-semibold">
              strategy {preview.planner_strategy}
            </div>
          </div>
          <p className="text-app-success mt-3 max-w-none text-xs leading-5 sm:text-sm">
            {preview.objective}
          </p>
          {preview.requires_approval ? (
            <p className="border-app-warning/25 bg-app-warning-soft text-app-warning mt-2 rounded-lg border px-3 py-2 text-xs">
              {t("builder.approvalGated")}
            </p>
          ) : null}
          <div className="mt-4 space-y-2">
            {preview.plan.map((step, index) => (
              <div
                key={`${step.step_name}:${index}`}
                className="border-app-success/25 bg-app-surface rounded-lg border px-3 py-2 sm:px-4 sm:py-3"
              >
                <div className="flex flex-col gap-1.5">
                  <span className="bg-app-success-soft text-app-success w-fit rounded-md px-2 py-0.5 font-mono text-xs font-semibold">
                    {step.tool_name}
                  </span>
                  <p className="text-app-ink min-w-0 text-sm leading-5 font-semibold break-words">
                    {step.step_name}
                  </p>
                </div>
                {step.rationale ? (
                  <p className="text-app-ink-muted mt-1 text-xs leading-5 sm:text-[12px]">
                    {step.rationale}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {previewError ? (
        <p role="alert" className="text-app-danger text-xs">
          {previewError}
        </p>
      ) : null}

      {executionError ? (
        <p role="alert" className="text-app-danger text-xs">
          {executionError}
        </p>
      ) : null}

      <div className="flex gap-3">
        <button
          type="button"
          onClick={() => previewMutation.mutate()}
          disabled={!canPreview}
          className="border-app-border bg-app-surface text-app-accent hover:bg-app-subtle flex-1 rounded-md border px-4 py-3 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50"
        >
          {previewMutation.isPending
            ? t("builder.buildingPlan")
            : t("builder.previewPlan")}
        </button>
        <button
          type="button"
          onClick={() => createMutation.mutate()}
          disabled={!canExecute}
          className="bg-app-accent text-app-on-accent hover:bg-app-border-control flex-1 rounded-md px-4 py-3 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50"
        >
          {createMutation.isPending
            ? t("builder.startingRun")
            : t("builder.executeWorkflow")}
        </button>
      </div>
    </div>
  );
}

// ── Page ───────────────────────────────────────────────────────────────────────

export function AgentWorkspacePage() {
  const t = useTranslations("agentWorkspace");
  const [explicitSelectedRunId, setExplicitSelectedRunId] = useState<
    string | null
  >(null);
  const detailRef = useRef<HTMLDivElement>(null);

  const runsInterval = useRealtimeAwareInterval(POLL_INTERVAL_MS);
  const runsQuery = useQuery({
    queryKey: queryKeys.agent.runs({ limit: RUN_LIST_LIMIT }),
    queryFn: () => listAgentRuns({ limit: RUN_LIST_LIMIT }),
    refetchInterval: runsInterval,
    refetchIntervalInBackground: false,
  });

  const handleRunCreated = useCallback((runId: string) => {
    setExplicitSelectedRunId(runId);
    setTimeout(() => {
      if (typeof detailRef.current?.scrollIntoView === "function") {
        detailRef.current.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      }
    }, 100);
  }, []);

  const runs = runsQuery.data?.runs ?? [];
  const selectedRunId = explicitSelectedRunId ?? runs[0]?.run_id ?? null;

  return (
    <div className="flex min-h-0 flex-col gap-4 px-4 py-6 sm:px-6">
      <div className="border-app-border from-app-surface rounded-lg border bg-gradient-to-r px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-app-ink-muted text-xs font-semibold">
              {t("page.eyebrow")}
            </p>
            <h1 className="text-app-ink mt-1 text-3xl font-semibold tracking-tight">
              {t("page.title")}
            </h1>
            <p className="text-app-ink-muted mt-2 max-w-3xl text-sm leading-6">
              {t("page.description")}
            </p>
          </div>
        </div>
      </div>

      <AgentApprovalQueuePanel />

      <div className="grid min-h-0 grid-cols-1 gap-4 xl:grid-cols-[320px_minmax(0,1fr)_320px]">
        <aside className="space-y-4">
          <section className="border-app-border bg-app-surface rounded-lg border p-4">
            <h2 className="text-app-ink-subtle mb-3 text-xs font-semibold">
              {t("newRun")}
            </h2>
            <NewRunForm onRunCreated={handleRunCreated} />
          </section>
        </aside>

        <main ref={detailRef} className="min-h-0">
          {selectedRunId ? (
            <section className="border-app-border bg-app-surface rounded-lg border p-4">
              <RunDetailPane key={selectedRunId} runId={selectedRunId} />
            </section>
          ) : (
            <section className="border-app-border bg-app-surface rounded-lg border p-8 text-center">
              <span className="material-symbols-outlined text-app-ink-subtle text-[48px]">
                robot_2
              </span>
              <p className="text-app-ink-subtle mt-2 text-sm font-semibold">
                {t("selectRun")}
              </p>
            </section>
          )}
        </main>

        <aside className="min-h-0">
          <section className="border-app-border bg-app-surface flex h-full flex-col rounded-lg border p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-app-ink-subtle text-xs font-semibold">
                {t("recentRuns")}
              </h2>
              {runsQuery.data && (
                <span className="text-app-ink-muted text-xs font-semibold">
                  {t("total", { count: runsQuery.data.total })}
                </span>
              )}
            </div>

            {runsQuery.isLoading && (
              <LoadingState title={t("loadingRuns")} compact />
            )}
            {runsQuery.isError && (
              <ErrorState
                error={runsQuery.error}
                onRetry={() => void runsQuery.refetch()}
                compact
              />
            )}
            {!runsQuery.isLoading &&
              !runsQuery.isError &&
              runs.length === 0 && (
                <EmptyState
                  title={t("noRuns.title")}
                  description={t("noRuns.description")}
                  compact
                />
              )}
            {runs.length > 0 && (
              <div className="space-y-2 overflow-y-auto pe-1">
                {runs.map((run) => (
                  <RunListItem
                    key={run.run_id}
                    run={run}
                    isSelected={selectedRunId === run.run_id}
                    onSelect={() => setExplicitSelectedRunId(run.run_id)}
                  />
                ))}
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
