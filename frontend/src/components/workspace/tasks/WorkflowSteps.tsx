"use client";

import { Check, Circle, LoaderCircle, X } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import {
  workflowSteps,
  type WorkflowStepState,
} from "@/components/workspace/tasks/workflow-steps";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

const ICON: Record<WorkflowStepState, [typeof Check, string]> = {
  waiting: [Circle, "text-app-ink-subtle"],
  running: [LoaderCircle, "text-app-accent motion-safe:animate-spin"],
  done: [Check, "text-app-accent"],
  failed: [X, "text-app-danger"],
};

/** Where a task is: what is done, what runs now, and what comes next. */
export function WorkflowSteps({ run }: { run: AgentRunDetailResponse }) {
  const t = useTranslations("agentWorkspace.workflowSteps");
  return (
    <ol aria-label={t("title")} className="space-y-2.5 text-sm">
      {workflowSteps(run).map(({ name, state }) => {
        const [Icon, tone] = ICON[state];
        return (
          <li
            key={name}
            aria-current={state === "running" ? "step" : undefined}
            className="flex items-center gap-2.5"
          >
            <Icon
              aria-hidden="true"
              className={clsx("h-4 w-4 shrink-0", tone)}
            />
            <span
              className={
                state === "waiting" ? "text-app-ink-subtle" : "text-app-ink"
              }
            >
              {t(`names.${name}`)}
              <span className="sr-only">, {t(`states.${state}`)}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
