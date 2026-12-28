"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { Disclosure } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createRagProfile,
  updateRagProfile,
  type RagProfileConfig,
  type RagProfileResponse,
} from "@/lib/api/rag-profiles";

const TOP_K = { min: 1, max: 100 };
const CONFIDENCE = { min: 0, max: 1, step: 0.05 };
const CONTEXT = { min: 256, max: 128_000 };
const RERANK_NUMBERS = [
  { key: "rerank_timeout_seconds", min: 0.1, max: 120, step: 0.1 },
  { key: "rerank_batch_size", min: 1, max: 200 },
  { key: "rerank_input_max_candidates", min: 1, max: 200 },
  { key: "rerank_max_candidate_chars", min: 128, max: 20_000 },
] as const;
const RANGES = {
  top_k: TOP_K,
  confidence_threshold: CONFIDENCE,
  max_context_tokens: CONTEXT,
  ...Object.fromEntries(
    RERANK_NUMBERS.map(({ key, ...range }) => [key, range]),
  ),
} as Record<NumberKey, { min: number; max: number; step?: number }>;
type NumberKey =
  | "top_k"
  | "confidence_threshold"
  | "max_context_tokens"
  | (typeof RERANK_NUMBERS)[number]["key"];

/** The settings this form shows, with the values the server would use. */
function toDraft(config: Partial<RagProfileConfig>) {
  const text = (value: unknown) => (value == null ? "" : String(value));
  return {
    top_k: text(config.top_k ?? 10),
    confidence_threshold: text(config.confidence_threshold ?? 0),
    max_context_tokens: text(config.max_context_tokens),
    rerank_timeout_seconds: text(config.rerank_timeout_seconds),
    rerank_batch_size: text(config.rerank_batch_size),
    rerank_input_max_candidates: text(config.rerank_input_max_candidates),
    rerank_max_candidate_chars: text(config.rerank_max_candidate_chars),
    rerank_provider: text(config.rerank_provider),
    rerank_model: text(config.rerank_model),
    model_provider: text(config.model_provider),
    model_name: text(config.model_name),
    prompt_template: text(config.prompt_template),
    rerank_enabled: config.rerank_enabled ?? false,
    rerank_fallback_behavior: config.rerank_fallback_behavior ?? "original",
    citation_strictness: config.citation_strictness ?? "moderate",
    safety_mode: config.safety_mode ?? "standard",
  };
}
type Draft = ReturnType<typeof toDraft>;

function toConfig(draft: Draft): RagProfileConfig {
  const number = (key: NumberKey) => readNumber(draft[key], RANGES[key]);
  const text = (value: string) => value.trim() || null;
  return {
    top_k: number("top_k"),
    confidence_threshold: number("confidence_threshold"),
    max_context_tokens: number("max_context_tokens"),
    rerank_timeout_seconds: number("rerank_timeout_seconds"),
    rerank_batch_size: number("rerank_batch_size"),
    rerank_input_max_candidates: number("rerank_input_max_candidates"),
    rerank_max_candidate_chars: number("rerank_max_candidate_chars"),
    rerank_provider: text(draft.rerank_provider),
    rerank_model: text(draft.rerank_model),
    model_provider: text(draft.model_provider),
    model_name: text(draft.model_name),
    prompt_template: text(draft.prompt_template),
    rerank_enabled: draft.rerank_enabled,
    rerank_fallback_behavior: draft.rerank_fallback_behavior,
    citation_strictness: draft.citation_strictness,
    safety_mode: draft.safety_mode,
  } as RagProfileConfig;
}

/** Adds or changes a search setup. */
export function RagProfileForm({
  profile,
  onClose,
  onSaved,
}: {
  profile: RagProfileResponse | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminSearchSetups");
  const [name, setName] = useState(profile?.name ?? "");
  const [description, setDescription] = useState(profile?.description ?? "");
  const [isDefault, setIsDefault] = useState(profile?.is_default ?? false);
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState(() => toDraft(profile?.config ?? {}));
  const set = (change: Partial<Draft>) =>
    setDraft((current) => ({ ...current, ...change }));

  const mutation = useMutation({
    mutationFn: () => {
      const shared = {
        name: name.trim(),
        description: description.trim() || null,
        set_as_default: isDefault,
        change_note: note.trim() || null,
      };
      return profile
        ? updateRagProfile(profile.profile_id, {
            ...shared,
            // The server replaces the whole setup: keep what is not shown here.
            config: { ...profile.config, ...toConfig(draft) },
          })
        : createRagProfile({ ...shared, config: toConfig(draft) });
    },
    onSuccess: onSaved,
  });

  const numbersOk = (Object.keys(RANGES) as NumberKey[]).every((key) => {
    const value = readNumber(draft[key], RANGES[key]);
    const required = key === "top_k" || key === "confidence_threshold";
    return value !== undefined && !(required && value === null);
  });
  const numberField = (key: NumberKey, hint?: string, required = false) => (
    <NumberField
      key={key}
      label={t(`fields.${key}`)}
      hint={hint}
      required={required}
      value={draft[key]}
      onChange={(value) => set({ [key]: value })}
      {...RANGES[key]}
    />
  );
  const textField = (
    key: "model_provider" | "model_name" | "rerank_provider" | "rerank_model",
    hint?: string,
  ) => (
    <Field label={t(`fields.${key}`)} hint={hint}>
      <Input
        dir="ltr"
        maxLength={key.endsWith("provider") ? 64 : 255}
        value={draft[key]}
        onChange={(event) => set({ [key]: event.target.value })}
      />
    </Field>
  );

  return (
    <FormDrawer
      title={profile ? profile.name : t("add")}
      submitLabel={profile ? t("form.save") : t("form.create")}
      canSubmit={name.trim() !== "" && numbersOk}
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      <Field label={t("fields.name")} required>
        <Input
          value={name}
          maxLength={255}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Field label={t("fields.description")}>
        <Textarea
          rows={2}
          maxLength={8000}
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
      </Field>
      {numberField("top_k", t("hints.top_k"), true)}
      {numberField("confidence_threshold", t("hints.confidence"), true)}
      <Field label={t("fields.citation_strictness")}>
        <Select
          value={draft.citation_strictness}
          onChange={(event) =>
            set({
              citation_strictness: event.target
                .value as Draft["citation_strictness"],
            })
          }
        >
          {(["strict", "moderate", "lenient"] as const).map((value) => (
            <option key={value} value={value}>
              {t(`citation.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t("fields.safety_mode")}>
        <Select
          value={draft.safety_mode}
          onChange={(event) =>
            set({ safety_mode: event.target.value as Draft["safety_mode"] })
          }
        >
          {(["strict", "standard", "permissive"] as const).map((value) => (
            <option key={value} value={value}>
              {t(`safety.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      <div className="space-y-5">
        <Checkbox
          label={t("fields.rerank_enabled")}
          description={t("hints.rerank")}
          checked={draft.rerank_enabled}
          onChange={(event) => set({ rerank_enabled: event.target.checked })}
        />
        {profile?.is_default ? null : (
          <Checkbox
            label={t("fields.isDefault")}
            description={t("hints.isDefault")}
            checked={isDefault}
            onChange={(event) => setIsDefault(event.target.checked)}
          />
        )}
      </div>
      {draft.rerank_enabled ? (
        <Disclosure label={t("form.rerank")}>
          <div className="space-y-5">
            {textField("rerank_provider", t("hints.empty"))}
            {textField("rerank_model")}
            {RERANK_NUMBERS.map(({ key }) => numberField(key))}
            <Field label={t("fields.rerank_fallback_behavior")}>
              <Select
                value={draft.rerank_fallback_behavior}
                onChange={(event) =>
                  set({
                    rerank_fallback_behavior: event.target
                      .value as Draft["rerank_fallback_behavior"],
                  })
                }
              >
                {(["original", "disabled"] as const).map((value) => (
                  <option key={value} value={value}>
                    {t(`fallback.${value}`)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </Disclosure>
      ) : null}
      <Disclosure label={t("form.more")}>
        <div className="space-y-5">
          {textField("model_provider", t("hints.empty"))}
          {textField("model_name")}
          {numberField("max_context_tokens", t("hints.empty"))}
          <Field
            label={t("fields.prompt_template")}
            hint={t("hints.prompt_template")}
          >
            <Textarea
              dir="auto"
              rows={5}
              maxLength={32_000}
              value={draft.prompt_template}
              onChange={(event) => set({ prompt_template: event.target.value })}
            />
          </Field>
        </div>
      </Disclosure>
      <Field label={t("fields.note")}>
        <Input
          value={note}
          maxLength={1000}
          onChange={(event) => setNote(event.target.value)}
        />
      </Field>
    </FormDrawer>
  );
}
