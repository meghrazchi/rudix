"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { PlanPreview } from "@/components/workspace/tasks/PlanPreview";
import { DetailRow } from "@/components/workspace/tasks/TaskParts";
import { TaskScopePicker } from "@/components/workspace/tasks/TaskScopePicker";
import {
  TASK_PRESETS,
  useTaskForm,
  type TaskForm,
} from "@/components/workspace/tasks/use-task-form";
import type { AgentRuntimeMode } from "@/lib/api/agent";
import type { WorkflowType } from "@/lib/api/workflow-planner";

const MODES = ["auto", "answer", "summarize", "compare"] as const;
const MAX_LENGTH = 4000;

const LIMITS = [
  { name: "max_steps", label: "maxSteps", min: 1, max: 50, step: 1 },
  { name: "max_tool_calls", label: "maxToolCalls", min: 1, max: 100, step: 1 },
  {
    name: "max_total_cost_usd",
    label: "maxCost",
    min: 0.5,
    max: 10,
    step: 0.5,
  },
] as const;

function money(value: number): string {
  return `$${value.toFixed(2)}`;
}

/** Way of working and limits: rarely changed, so behind one row. */
function MoreSettings({ form }: { form: TaskForm }) {
  const t = useTranslations("agentWorkspace");
  return (
    <div className="border-app-border border-y">
      <DetailRow
        summary={
          <span className="text-app-ink-muted">
            {t("builder.moreSettings")}
          </span>
        }
      >
        <Field
          label={t("builder.executionMode")}
          hint={t(`modes.${form.mode}.description`)}
        >
          <Select
            value={form.mode}
            onChange={(event) =>
              form.setMode(event.target.value as AgentRuntimeMode)
            }
          >
            {MODES.map((mode) => (
              <option key={mode} value={mode}>
                {t(`modes.${mode}.label`)}
              </option>
            ))}
          </Select>
        </Field>
        {LIMITS.map(({ name, label, min, max, step }) => {
          const value = form.limits[name];
          return (
            <label key={name} className="block">
              <span className="text-app-ink flex justify-between gap-3">
                <span>{t(`builder.${label}`)}</span>
                <span className="text-app-ink-muted">
                  {name === "max_total_cost_usd" ? money(value) : value}
                </span>
              </span>
              <input
                type="range"
                min={min}
                max={max}
                step={step}
                value={value}
                onChange={(event) =>
                  form.setLimit(name, Number(event.target.value))
                }
                className="accent-app-accent app-focus mt-1 w-full rounded"
              />
            </label>
          );
        })}
        <p className="text-app-ink-muted">
          {t("builder.estimateSummary", {
            steps: form.estimate.steps,
            cost: money(form.estimate.costUsd),
          })}
        </p>
      </DetailRow>
    </div>
  );
}

/** Describe the task, look at the plan, then start it. */
export function NewTaskForm({
  onCreated,
}: {
  onCreated: (runId: string) => void;
}) {
  const t = useTranslations("agentWorkspace");
  const form = useTaskForm(onCreated);
  const { plan, preview, start } = form;
  const canStart = plan !== null || start.isPending;

  return (
    <section className="max-w-3xl space-y-5">
      <h2 className="text-app-ink text-lg font-semibold">{t("newRun")}</h2>
      <Field
        label={t("builder.objective")}
        hint={`${form.objective.length}/${MAX_LENGTH}`}
      >
        <Textarea
          rows={4}
          maxLength={MAX_LENGTH}
          value={form.objective}
          placeholder={t("builder.objectivePlaceholder")}
          onChange={(event) => form.setObjective(event.target.value)}
        />
      </Field>
      <Field
        label={t("builder.workflowPreset")}
        hint={t(`presets.${form.workflowType}.description`)}
      >
        <Select
          value={form.workflowType}
          onChange={(event) =>
            form.choosePreset(event.target.value as WorkflowType)
          }
        >
          {Object.keys(TASK_PRESETS).map((type) => (
            <option key={type} value={type}>
              {t(`presets.${type}.label`)}
            </option>
          ))}
        </Select>
      </Field>
      {form.objective ? null : (
        <Button
          size="sm"
          variant="ghost"
          className="-ms-3 -mt-3"
          onClick={() => form.setObjective(form.exampleObjective)}
        >
          {t("builder.useExample")}
        </Button>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="text-app-ink font-medium">{t("scope.title")}</span>
        <TaskScopePicker scope={form.scope} />
      </div>
      <MoreSettings form={form} />
      {plan ? <PlanPreview plan={plan} /> : null}
      {form.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {form.error}
        </p>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          variant={canStart ? "secondary" : "primary"}
          loading={preview.isPending}
          disabled={!form.canPreview}
          onClick={() => preview.mutate()}
        >
          {t(
            preview.isPending ? "builder.buildingPlan" : "builder.previewPlan",
          )}
        </Button>
        {canStart ? (
          <Button
            variant="primary"
            loading={start.isPending}
            onClick={() => start.mutate()}
          >
            {t(
              start.isPending
                ? "builder.startingRun"
                : "builder.executeWorkflow",
            )}
          </Button>
        ) : null}
      </div>
    </section>
  );
}
