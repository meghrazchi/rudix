"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { Disclosure } from "@/components/admin/kit/Section";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  updateModelProviderSettings,
  type ModelProviderSettingsResponse,
  type UpdateModelProviderSettingsRequest,
} from "@/lib/api/model-provider-settings";
import { CHAT_MODEL_PROVIDERS } from "@/lib/schemas/model-credentials";

const TEXTS = [
  { key: "provider", label: "fields.provider", example: "openai" },
  { key: "llm_model", label: "fields.llmModel", example: "gpt-4o" },
  {
    key: "embedding_model",
    label: "fields.embeddingModel",
    example: "text-embedding-3-small",
  },
  { key: "fallback_model", label: "fields.fallbackModel", example: "" },
] as const;
const NUMBERS = [
  { key: "max_tokens", label: "fields.maxTokens", min: 1, max: 1_000_000 },
  { key: "timeout_seconds", label: "fields.timeout", min: 1, max: 600 },
  { key: "max_retries", label: "fields.maxRetries", min: 0, max: 10 },
] as const;
type FieldKey = (typeof TEXTS)[number]["key"] | (typeof NUMBERS)[number]["key"];

const splitNames = (value: string) =>
  value
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean);

/** Model choices of the organization; an empty field keeps the default. */
export function ModelSettingsForm({
  settings,
  onClose,
  onSaved,
}: {
  settings: ModelProviderSettingsResponse | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminModelProvider");
  const saved = (key: FieldKey) => String(settings?.[key] ?? "");
  const [values, setValues] = useState<Record<FieldKey, string>>({
    provider: saved("provider"),
    llm_model: saved("llm_model"),
    embedding_model: saved("embedding_model"),
    fallback_model: saved("fallback_model"),
    max_tokens: saved("max_tokens"),
    timeout_seconds: saved("timeout_seconds"),
    max_retries: saved("max_retries"),
  });
  const [disabled, setDisabled] = useState(
    settings?.disabled_models.join(", ") ?? "",
  );
  const [note, setNote] = useState("");
  const mutation = useMutation({
    mutationFn: updateModelProviderSettings,
    onSuccess: onSaved,
  });

  const set = (key: FieldKey) => (value: string) =>
    setValues((current) => ({ ...current, [key]: value }));
  // The server reads an empty value as "keep", so emptying would do nothing.
  const cleared = (key: FieldKey) =>
    saved(key) !== "" && values[key].trim() === "";
  const canSave =
    [...TEXTS, ...NUMBERS].every(({ key }) => !cleared(key)) &&
    NUMBERS.every(
      ({ key, ...range }) => readNumber(values[key], range) !== undefined,
    );

  function save() {
    const payload: UpdateModelProviderSettingsRequest = {
      disabled_models: splitNames(disabled),
    };
    for (const { key } of TEXTS) {
      if (values[key].trim()) payload[key] = values[key].trim();
    }
    for (const { key, ...range } of NUMBERS) {
      const value = readNumber(values[key], range);
      if (value != null) payload[key] = value;
    }
    if (note.trim()) payload.change_note = note.trim();
    mutation.mutate(payload);
  }

  return (
    <FormDrawer
      title={t("change")}
      submitLabel={t("form.save")}
      canSubmit={canSave}
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={save}
      onClose={onClose}
    >
      <p className="text-app-ink-muted text-sm">{t("form.intro")}</p>
      <datalist id="model-provider-options">
        {CHAT_MODEL_PROVIDERS.map((provider) => (
          <option key={provider} value={provider} />
        ))}
      </datalist>
      {TEXTS.map(({ key, label, example }) => (
        <Field
          key={key}
          label={t(label)}
          hint={key === "fallback_model" ? t("form.fallbackHint") : undefined}
          error={cleared(key) ? t("form.cannotClear") : null}
        >
          <Input
            dir="ltr"
            list={key === "provider" ? "model-provider-options" : undefined}
            maxLength={key === "provider" ? 64 : 255}
            value={values[key]}
            placeholder={example}
            onChange={(event) => set(key)(event.target.value)}
          />
        </Field>
      ))}
      <Disclosure label={t("form.limits")}>
        <div className="space-y-5">
          {NUMBERS.map(({ key, label, ...range }) => (
            <NumberField
              key={key}
              label={t(label)}
              value={values[key]}
              onChange={set(key)}
              error={cleared(key) ? t("form.cannotClear") : null}
              {...range}
            />
          ))}
          <Field
            label={t("fields.disabledModels")}
            hint={t("form.disabledHint")}
          >
            <Input
              dir="ltr"
              value={disabled}
              onChange={(event) => setDisabled(event.target.value)}
            />
          </Field>
        </div>
      </Disclosure>
      <Field label={t("fields.changeNote")} hint={t("form.noteHint")}>
        <Input
          value={note}
          maxLength={1000}
          onChange={(event) => setNote(event.target.value)}
        />
      </Field>
    </FormDrawer>
  );
}
