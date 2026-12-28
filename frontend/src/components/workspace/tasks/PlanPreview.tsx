"use client";

import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import type { WorkflowPlanPreviewResponse } from "@/lib/api/workflow-planner";

/** The steps the agent plans to take, shown before anything runs. */
export function PlanPreview({ plan }: { plan: WorkflowPlanPreviewResponse }) {
  const t = useTranslations("agentWorkspace.builder");
  return (
    <section className="text-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 className="text-app-ink text-base font-medium">
          {t("planPreview")}
        </h3>
        <span className="text-app-ink-subtle">
          {t("strategy", { strategy: plan.planner_strategy })}
        </span>
      </div>
      <p className="text-app-ink-muted mt-1">
        <bdi>{plan.objective}</bdi>
      </p>
      {plan.requires_approval ? (
        <p className="mt-2">
          <StatusText tone="warning" label={t("approvalGated")} />
        </p>
      ) : null}
      <ol className="marker:text-app-ink-subtle mt-3 list-decimal space-y-3 ps-5">
        {plan.plan.map((step, index) => (
          <li key={`${step.step_name}:${index}`} className="ps-1">
            <span className="flex flex-wrap items-baseline gap-x-3">
              <bdi className="text-app-ink font-medium break-words">
                {step.step_name}
              </bdi>
              <bdi className="text-app-ink-subtle font-mono text-xs">
                {step.tool_name}
              </bdi>
            </span>
            {step.rationale ? (
              <span className="text-app-ink-muted block">
                <bdi>{step.rationale}</bdi>
              </span>
            ) : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
