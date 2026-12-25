"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useTaskScope } from "@/components/workspace/tasks/use-task-scope";
import { createAgentRun, type AgentRuntimeMode } from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  previewWorkflowPlan,
  type WorkflowPlanPreviewResponse,
  type WorkflowType,
} from "@/lib/api/workflow-planner";

export const TASK_PRESETS: Record<
  WorkflowType,
  { mode: AgentRuntimeMode; rerank: boolean }
> = {
  audit_evidence_pack: { mode: "compare", rerank: true },
  policy_comparison: { mode: "compare", rerank: true },
  contract_obligation_analysis: { mode: "compare", rerank: true },
  onboarding_faq_preparation: { mode: "summarize", rerank: false },
  connector_content_summarization: { mode: "summarize", rerank: true },
  low_confidence_answer_investigation: { mode: "answer", rerank: true },
};

/** Rough size of the task, from the length of its text and the limits. */
export function estimateBudget(
  objective: string,
  maxSteps: number,
  maxCostUsd: number,
): { steps: number; costUsd: number } {
  const length = objective.trim().length;
  const steps = Math.min(
    maxSteps,
    Math.max(4, length > 0 ? Math.ceil(length / 80) : 4),
  );
  const cost = Math.round(Math.max(0.4, steps * 0.15) * 100) / 100;
  return { steps, costUsd: Math.min(maxCostUsd, cost) };
}

/** State of the "new task" form: any edit makes the shown plan stale. */
export function useTaskForm(onCreated: (runId: string) => void) {
  const t = useTranslations("agentWorkspace.presets");
  const [workflowType, setWorkflowType] = useState<WorkflowType>(
    "audit_evidence_pack",
  );
  const [objective, setObjective] = useState("");
  const [mode, setMode] = useState<AgentRuntimeMode>("compare");
  const [limits, setLimits] = useState({
    max_steps: 12,
    max_tool_calls: 30,
    max_total_cost_usd: 2.5,
  });
  const [plan, setPlan] = useState<WorkflowPlanPreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  function edited() {
    setPlan(null);
    setError(null);
  }
  const scope = useTaskScope(edited);

  const exampleObjective = t(`${workflowType}.objective`);
  const text = objective.trim() || exampleObjective;
  const buildRequest = () => ({
    objective: text,
    mode,
    question: text,
    document_query: text,
    document_ids: scope.payload.document_ids,
    source_scope: scope.payload.source_scope,
    rerank: TASK_PRESETS[workflowType].rerank,
    budget: limits,
  });

  const preview = useMutation({
    mutationFn: () =>
      previewWorkflowPlan({
        workflow_type: workflowType,
        request: buildRequest(),
      }),
    onSuccess: (data) => {
      setPlan(data);
      setError(null);
    },
    onError: (failure) => setError(getApiErrorMessage(failure)),
  });

  const start = useMutation({
    mutationFn: () =>
      createAgentRun({
        agentic_mode: true,
        request: plan?.request ?? buildRequest(),
      }),
    onSuccess: (data) => onCreated(data.run.run_id),
    onError: (failure) => setError(getApiErrorMessage(failure)),
  });

  return {
    scope,
    workflowType,
    objective,
    mode,
    limits,
    plan,
    error,
    preview,
    start,
    exampleObjective,
    estimate: estimateBudget(
      objective || exampleObjective,
      limits.max_steps,
      limits.max_total_cost_usd,
    ),
    canPreview:
      (objective.trim().length >= 3 || Boolean(plan?.request.objective)) &&
      !preview.isPending,
    setObjective: (value: string) => {
      setObjective(value);
      edited();
    },
    setMode: (value: AgentRuntimeMode) => {
      setMode(value);
      edited();
    },
    setLimit: (name: keyof typeof limits, value: number) => {
      setLimits((previous) => ({ ...previous, [name]: value }));
      edited();
    },
    choosePreset: (type: WorkflowType) => {
      setWorkflowType(type);
      setMode(TASK_PRESETS[type].mode);
      setObjective(t(`${type}.objective`));
      edited();
    },
  };
}

export type TaskForm = ReturnType<typeof useTaskForm>;
