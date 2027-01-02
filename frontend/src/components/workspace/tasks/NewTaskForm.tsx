"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { TaskScopePicker } from "@/components/workspace/tasks/TaskScopePicker";
import {
  TASK_TYPES,
  useTaskForm,
  type TaskForm,
} from "@/components/workspace/tasks/use-task-form";
import type { WorkflowType } from "@/lib/api/workflow-planner";

const MAX_LENGTH = 4000;

/** The documents that fit the text; only the ticked ones are read. */
function OfferedDocuments({ form }: { form: TaskForm }) {
  const t = useTranslations("agentWorkspace.builder");
  if (!form.offered) return null;
  if (form.offered.length === 0) {
    return (
      <p role="status" className="text-app-ink-muted text-sm">
        {t("noDocumentsFound")}
      </p>
    );
  }
  return (
    <fieldset disabled={form.isBusy}>
      <legend className="text-app-ink text-sm font-medium">
        {t("documentsFound", { count: form.offered.length })}
      </legend>
      <p className="text-app-ink-subtle mt-0.5 text-sm">{t("documentsHint")}</p>
      <ul className="mt-3 space-y-2">
        {form.offered.map(({ document_id: id, filename }) => (
          <li key={id}>
            <Checkbox
              label={filename}
              checked={form.chosen.includes(id)}
              onChange={() => form.toggleDocument(id)}
            />
          </li>
        ))}
      </ul>
    </fieldset>
  );
}

function submitLabel(form: TaskForm): string {
  if (form.find.isPending) return "findingDocuments";
  if (form.start.isPending) return "startingRun";
  return form.needsSearch ? "findDocuments" : "executeWorkflow";
}

/** What kind of task, what it should do, and which documents it may read. */
export function NewTaskForm({
  onCreated,
}: {
  onCreated: (runId: string) => void;
}) {
  const t = useTranslations("agentWorkspace");
  const form = useTaskForm(onCreated);

  return (
    <form
      className="max-w-3xl space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        form.submit();
      }}
    >
      <h2 className="text-app-ink text-lg font-semibold">{t("newRun")}</h2>
      <Field
        label={t("builder.workflowPreset")}
        hint={t(`presets.${form.workflowType}.description`)}
      >
        <Select
          value={form.workflowType}
          onChange={(event) =>
            form.setWorkflowType(event.target.value as WorkflowType)
          }
        >
          {Object.keys(TASK_TYPES).map((type) => (
            <option key={type} value={type}>
              {t(`presets.${type}.label`)}
            </option>
          ))}
        </Select>
      </Field>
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
      {form.objective ? null : (
        <Button
          size="sm"
          variant="ghost"
          className="-ms-3 -mt-3"
          onClick={form.useExample}
        >
          {t("builder.useExample")}
        </Button>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="text-app-ink font-medium">{t("scope.title")}</span>
        <TaskScopePicker scope={form.scope} />
      </div>
      <OfferedDocuments form={form} />
      {form.tooFew ? (
        <p role="status" className="text-app-ink-muted text-sm">
          {t("builder.tooFewDocuments", { count: form.minDocuments })}
        </p>
      ) : null}
      {form.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {form.error}
        </p>
      ) : null}
      <div className="flex justify-end">
        <Button
          type="submit"
          variant="primary"
          loading={form.isBusy}
          disabled={!form.canSubmit}
        >
          {t(`builder.${submitLabel(form)}`)}
        </Button>
      </div>
    </form>
  );
}
