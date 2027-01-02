"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useTaskScope } from "@/components/workspace/tasks/use-task-scope";
import { createAgentRun } from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  findWorkflowDocuments,
  type WorkflowDocument,
  type WorkflowType,
} from "@/lib/api/workflow-planner";

/** Kinds of task, and how many documents each one needs. */
export const TASK_TYPES: Record<WorkflowType, { minDocuments: number }> = {
  policy_comparison: { minDocuments: 2 },
  contract_obligation_analysis: { minDocuments: 1 },
  audit_evidence_pack: { minDocuments: 1 },
  onboarding_faq_preparation: { minDocuments: 1 },
  connector_content_summarization: { minDocuments: 1 },
  low_confidence_answer_investigation: { minDocuments: 1 },
};

const MIN_TEXT = 3;

/**
 * State of the "new task" form. Without chosen sources it first offers the
 * documents that fit the text: what a person leaves out is not read, which
 * makes the result better and cheaper.
 */
export function useTaskForm(onCreated: (runId: string) => void) {
  const t = useTranslations("agentWorkspace.presets");
  const queryClient = useQueryClient();
  const [workflowType, setWorkflowType] =
    useState<WorkflowType>("policy_comparison");
  const [objective, setObjective] = useState("");
  /** Offered documents, `null` as long as nothing was searched. */
  const [offered, setOffered] = useState<WorkflowDocument[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  function edited() {
    setOffered(null);
    setError(null);
  }
  const scope = useTaskScope(edited);

  const text = objective.trim();
  const { document_ids: picked, source_scope: sourceScope } = scope.payload;
  const hasScope = Boolean(picked || sourceScope);
  const documentIds = picked ?? (sourceScope ? [] : chosen);
  const { minDocuments } = TASK_TYPES[workflowType];
  // How many documents a collection or connector has is known to the server.
  const tooFew =
    !sourceScope &&
    (hasScope || Boolean(offered?.length)) &&
    documentIds.length < minDocuments;
  const needsSearch = !hasScope && !offered?.length;

  const find = useMutation({
    mutationFn: () => findWorkflowDocuments(text),
    onSuccess: (documents) => {
      setOffered(documents);
      setChosen(
        documents
          .filter(({ suggested }) => suggested)
          .map(({ document_id }) => document_id),
      );
    },
    onError: (failure) => setError(getApiErrorMessage(failure)),
  });

  const start = useMutation({
    mutationFn: () =>
      createAgentRun({
        agentic_mode: true,
        request: {
          objective: text,
          question: text,
          workflow_type: workflowType,
          document_ids: documentIds,
          source_scope: sourceScope,
        },
      }),
    onSuccess: async (data) => {
      onCreated(data.run.run_id);
      await queryClient.invalidateQueries({ queryKey: queryKeys.agent.all });
    },
    onError: (failure) => setError(getApiErrorMessage(failure)),
  });

  const isBusy = find.isPending || start.isPending;
  return {
    scope,
    workflowType,
    setWorkflowType,
    objective,
    offered,
    chosen,
    error,
    find,
    start,
    isBusy,
    tooFew,
    minDocuments,
    needsSearch,
    canSubmit: text.length >= MIN_TEXT && !isBusy && !tooFew,
    submit: () => {
      setError(null);
      (needsSearch ? find : start).mutate();
    },
    useExample: () => {
      setObjective(t(`${workflowType}.objective`));
      edited();
    },
    setObjective: (value: string) => {
      setObjective(value);
      edited();
    },
    toggleDocument: (id: string) =>
      setChosen((previous) =>
        previous.includes(id)
          ? previous.filter((other) => other !== id)
          : [...previous, id],
      ),
  };
}

export type TaskForm = ReturnType<typeof useTaskForm>;
