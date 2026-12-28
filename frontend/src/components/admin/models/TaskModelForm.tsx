"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { Disclosure } from "@/components/admin/kit/Section";
import { ModelKeySourceHint } from "@/components/admin/model-keys/ModelKeySourceHint";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  upsertModelProfile,
  validateModelProfile,
  type ModelProfileResponse,
  type ResolvedTaskProfile,
  type TaskType,
} from "@/lib/api/model-profiles";
import {
  CHAT_MODEL_PROVIDERS,
  RERANK_ADAPTERS,
} from "@/lib/schemas/model-credentials";

const TOKENS = { min: 1, max: 1_000_000 };
const TEMPERATURE = { min: 0, max: 2, step: 0.1 };
const EXAMPLES: Partial<Record<TaskType, string>> = {
  embeddings: "text-embedding-3-small",
  rerank: "rerank-v3.5",
};

const text = (value: string | number | null | undefined) =>
  value == null ? "" : String(value);

/** Model for one kind of work, starting from what is used now. */
export function TaskModelForm({
  task,
  existing,
  resolved,
  onClose,
  onSaved,
}: {
  task: TaskType;
  existing: ModelProfileResponse | undefined;
  resolved: ResolvedTaskProfile | undefined;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminModelProfiles");
  const taskName = t(`tasks.${task}`);
  const now = existing ?? resolved;
  const [values, setValues] = useState({
    name: existing?.profile_name ?? "",
    provider: text(now?.provider_type),
    model: text(now?.base_model),
    fallback: text(now?.fallback_provider_key),
    maxTokens: text(now?.max_tokens),
    temperature: text(now?.temperature),
    json: now?.json_mode ?? false,
    streaming: now?.streaming ?? true,
    experimental: existing?.is_experimental ?? false,
    note: "",
  });
  const set = (change: Partial<typeof values>) => {
    mutation.reset();
    setValues((current) => ({ ...current, ...change }));
  };

  const maxTokens = readNumber(values.maxTokens, TOKENS);
  const temperature = readNumber(values.temperature, TEMPERATURE);
  const mutation = useMutation({
    mutationFn: async () => {
      const shared = {
        provider_type: values.provider.trim(),
        base_model: values.model.trim(),
        json_mode: values.json,
        is_experimental: values.experimental,
        fallback_provider_key: values.fallback.trim() || null,
      };
      const check = await validateModelProfile({ task_type: task, ...shared });
      if (!check.valid) return check.issues;
      await upsertModelProfile(task, {
        ...shared,
        profile_name: values.name.trim() || taskName,
        max_tokens: maxTokens ?? null,
        temperature: temperature ?? null,
        streaming: values.streaming,
        change_note: values.note.trim() || null,
        // Not editable here; saving must not drop them.
        ...(existing
          ? {
              context_window: existing.context_window ?? null,
              cost_metadata: existing.cost_metadata,
            }
          : {}),
      });
      return null;
    },
    onSuccess: (issues) => {
      if (!issues) onSaved();
    },
  });

  const providers = task === "rerank" ? RERANK_ADAPTERS : CHAT_MODEL_PROVIDERS;
  return (
    <FormDrawer
      title={taskName}
      submitLabel={t("save")}
      canSubmit={
        values.provider.trim() !== "" &&
        values.model.trim() !== "" &&
        maxTokens !== undefined &&
        temperature !== undefined
      }
      pending={mutation.isPending}
      error={
        mutation.isError
          ? getApiErrorMessage(mutation.error)
          : (mutation.data?.map((issue) => issue.message).join(" ") ?? null)
      }
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      {task === "utility" || task === "rerank" ? (
        <p className="text-app-ink-muted">{t(`taskHints.${task}`)}</p>
      ) : null}
      <datalist id="task-provider-options">
        {providers.map((provider) => (
          <option key={provider} value={provider} />
        ))}
      </datalist>
      <datalist id="reserve-provider-options">
        {CHAT_MODEL_PROVIDERS.map((provider) => (
          <option key={provider} value={provider} />
        ))}
      </datalist>
      <Field
        label={t(task === "rerank" ? "fields.method" : "fields.provider")}
        required
      >
        <Input
          dir="ltr"
          list="task-provider-options"
          maxLength={64}
          value={values.provider}
          onChange={(event) => set({ provider: event.target.value })}
        />
      </Field>
      <ModelKeySourceHint
        provider={values.provider.trim()}
        className="text-app-ink-muted -mt-3 text-[13px]"
      />
      <Field label={t("fields.model")} required>
        <Input
          dir="ltr"
          maxLength={255}
          value={values.model}
          placeholder={EXAMPLES[task] ?? "gpt-4o"}
          onChange={(event) => set({ model: event.target.value })}
        />
      </Field>
      <Disclosure label={t("more")}>
        <div className="space-y-5">
          <Field label={t("fields.fallback")} hint={t("fields.fallbackHint")}>
            <Input
              dir="ltr"
              list="reserve-provider-options"
              maxLength={64}
              value={values.fallback}
              onChange={(event) => set({ fallback: event.target.value })}
            />
          </Field>
          <NumberField
            label={t("fields.maxTokens")}
            value={values.maxTokens}
            onChange={(value) => set({ maxTokens: value })}
            {...TOKENS}
          />
          <NumberField
            label={t("fields.temperature")}
            hint={t("fields.temperatureHint")}
            value={values.temperature}
            onChange={(value) => set({ temperature: value })}
            {...TEMPERATURE}
          />
          <Checkbox
            label={t("fields.streaming")}
            checked={values.streaming}
            onChange={(event) => set({ streaming: event.target.checked })}
          />
          <Checkbox
            label={t("fields.json")}
            checked={values.json}
            onChange={(event) => set({ json: event.target.checked })}
          />
          <Checkbox
            label={t("fields.experimental")}
            checked={values.experimental}
            onChange={(event) => set({ experimental: event.target.checked })}
          />
          <Field label={t("fields.name")}>
            <Input
              value={values.name}
              maxLength={100}
              placeholder={taskName}
              onChange={(event) => set({ name: event.target.value })}
            />
          </Field>
        </div>
      </Disclosure>
      <Field label={t("fields.note")}>
        <Input
          value={values.note}
          maxLength={1000}
          onChange={(event) => set({ note: event.target.value })}
        />
      </Field>
    </FormDrawer>
  );
}
