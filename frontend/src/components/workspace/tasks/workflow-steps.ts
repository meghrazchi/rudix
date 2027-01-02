import type { AgentRunDetailResponse } from "@/lib/api/agent";

/** Steps of every workflow run, in their order. */
const STEPS = [
  "read_documents",
  "draft_sections",
  "check_sources",
  "build_report",
] as const;
/** Only in runs that were started without chosen documents. */
const FIND_STEP = "discover_documents";

export type WorkflowStepName = (typeof STEPS)[number] | typeof FIND_STEP;
export type WorkflowStepState = "waiting" | "running" | "done" | "failed";

const STATE: Record<string, WorkflowStepState> = {
  completed: "done",
  running: "running",
  failed: "failed",
};

/** Every step of a run, also those still to come. */
export function workflowSteps(
  run: Pick<AgentRunDetailResponse, "steps">,
): { name: WorkflowStepName; state: WorkflowStepState }[] {
  const status = new Map(
    run.steps.map((step) => [step.step_name, step.status]),
  );
  const names = status.has(FIND_STEP) ? [FIND_STEP, ...STEPS] : STEPS;
  return names.map((name) => ({
    name: name as WorkflowStepName,
    state: STATE[status.get(name) ?? ""] ?? "waiting",
  }));
}
