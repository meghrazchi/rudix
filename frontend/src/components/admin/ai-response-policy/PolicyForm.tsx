"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  allowedCannotClear,
  CONFIDENCE,
  isDraftValid,
  SOURCES,
  toCreateRequest,
  toDraft,
  toUpdateRequest,
  type PolicyDraft,
} from "@/components/admin/ai-response-policy/policyDraft";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Notice } from "@/components/admin/kit/Notice";
import { NumberField } from "@/components/admin/kit/NumberField";
import { Disclosure } from "@/components/admin/kit/Section";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import {
  createAiResponsePolicy,
  updateAiResponsePolicy,
  type AiResponsePolicyResponse,
} from "@/lib/api/ai-response-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation } from "@/lib/api/query";

const CHOICES = {
  citations: ["required", "recommended", "disabled"],
  unsure: ["refuse", "warn", "allow"],
  stale: ["warn", "refuse", "ignore"],
  position: ["prepend", "append"],
} as const;

/** Adds or changes a set of answer rules. */
export function PolicyForm({
  policy,
  onClose,
}: {
  policy: AiResponsePolicyResponse | null;
  onClose: () => void;
}) {
  const t = useTranslations("adminAnswerRules");
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState(() => toDraft(policy));
  const set = (change: Partial<PolicyDraft>) =>
    setDraft((current) => ({ ...current, ...change }));
  const mutation = useMutation({
    mutationFn: () =>
      policy
        ? updateAiResponsePolicy(policy.policy_id, toUpdateRequest(draft))
        : createAiResponsePolicy(toCreateRequest(draft)),
    onSuccess: () => {
      void invalidateAfterMutation(
        queryClient,
        policy ? "ai-response-policy.update" : "ai-response-policy.create",
      );
      onClose();
    },
  });

  const choice = (field: keyof typeof CHOICES) => (
    <Field label={t(`fields.${field}`)}>
      <Select
        value={draft[field]}
        onChange={(event) => set({ [field]: event.target.value })}
      >
        {CHOICES[field].map((value) => (
          <option key={value} value={value}>
            {t(`${field}.${value}`)}
          </option>
        ))}
      </Select>
    </Field>
  );
  const longText = (field: "disclaimer" | "refusal", max: number) => (
    <Field label={t(`fields.${field}`)} hint={t(`hints.${field}`)}>
      <Textarea
        rows={2}
        maxLength={max}
        value={draft[field]}
        onChange={(event) => set({ [field]: event.target.value })}
      />
    </Field>
  );

  return (
    <FormDrawer
      title={policy ? policy.policy_name : t("add")}
      submitLabel={policy ? t("form.save") : t("add")}
      canSubmit={isDraftValid(policy, draft)}
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      {policy?.is_active ? (
        <Notice tone="warning">{t("form.active")}</Notice>
      ) : null}
      <Field label={t("fields.name")} required>
        <Input
          value={draft.name}
          maxLength={128}
          onChange={(event) => set({ name: event.target.value })}
        />
      </Field>
      <Field label={t("fields.description")}>
        <Textarea
          rows={2}
          maxLength={1024}
          value={draft.description}
          onChange={(event) => set({ description: event.target.value })}
        />
      </Field>
      {choice("citations")}
      <NumberField
        label={t("fields.confidence")}
        hint={t("hints.confidence")}
        value={draft.confidence}
        onChange={(confidence) => set({ confidence })}
        {...CONFIDENCE}
      />
      {choice("unsure")}
      <Field label={t("fields.blocked")} hint={t("hints.commas")}>
        <Input
          value={draft.blocked}
          onChange={(event) => set({ blocked: event.target.value })}
        />
      </Field>
      <Disclosure label={t("form.more")}>
        <div className="space-y-5">
          <Field
            label={t("fields.allowed")}
            hint={t("hints.allowed")}
            error={
              allowedCannotClear(policy, draft) ? t("form.cannotClear") : null
            }
          >
            <Input
              value={draft.allowed}
              onChange={(event) => set({ allowed: event.target.value })}
            />
          </Field>
          <NumberField
            label={t("fields.sources")}
            hint={t("hints.sources")}
            value={draft.sources}
            onChange={(sources) => set({ sources })}
            {...SOURCES}
          />
          {choice("stale")}
          {longText("disclaimer", 2048)}
          {choice("position")}
          {longText("refusal", 1024)}
        </div>
      </Disclosure>
    </FormDrawer>
  );
}
