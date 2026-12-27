"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { addVariant } from "@/lib/api/ab-testing";
import { listModelProfiles } from "@/lib/api/model-profiles";
import { listPromptTemplates } from "@/lib/api/prompt-templates";
import { listRagProfiles } from "@/lib/api/rag-profiles";

/**
 * One setup of the test: a name and what is different about it. Everything is
 * chosen from a list; what is left alone stays as in the workspace.
 */
export function VariantDialog({
  testId,
  onClose,
}: {
  testId: string;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.variant");
  const ui = useTranslations("ui");
  const client = useQueryClient();
  const errorText = useErrorText();
  const [label, setLabel] = useState("");
  const [searchId, setSearchId] = useState("");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const searches = useQuery({
    queryKey: ["evaluations", "variant-options", "search"],
    queryFn: () => listRagProfiles({ limit: 100 }),
  });
  const models = useQuery({
    queryKey: ["evaluations", "models"],
    queryFn: listModelProfiles,
  });
  const prompts = useQuery({
    queryKey: ["evaluations", "variant-options", "prompts"],
    queryFn: () => listPromptTemplates({ limit: 100 }),
  });
  const search = searches.data?.items.find(
    (item) => item.profile_id === searchId,
  );
  const add = useMutation({
    mutationFn: () =>
      addVariant(testId, {
        label: label.trim(),
        ...(search
          ? {
              rag_profile_id: search.profile_id,
              rag_profile_version: search.version,
            }
          : {}),
        ...(model ? { model_profile_key: model } : {}),
        ...(prompt ? { prompt_template_version_id: prompt } : {}),
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["evaluations", "ab-tests"] });
      onClose();
    },
  });
  const failure = errorText(
    add.error ?? searches.error ?? models.error ?? prompts.error,
  );
  const select = (
    name: "search" | "model" | "prompt",
    value: string,
    onChange: (value: string) => void,
    options: readonly { value: string; label: string }[],
  ) => (
    <Field label={t(name)}>
      <Select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{t("asInWorkspace")}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </Select>
    </Field>
  );
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("description")}
      footer={
        <>
          <Button onClick={onClose}>{ui("cancel")}</Button>
          <Button
            variant="primary"
            loading={add.isPending}
            disabled={!label.trim()}
            onClick={() => add.mutate()}
          >
            {t("add")}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <Field label={t("name")}>
          <Input
            data-overlay-autofocus="true"
            maxLength={128}
            value={label}
            placeholder={t("namePlaceholder")}
            onChange={(event) => setLabel(event.target.value)}
          />
        </Field>
        {select(
          "search",
          searchId,
          setSearchId,
          (searches.data?.items ?? []).map((item) => ({
            value: item.profile_id,
            label: item.name,
          })),
        )}
        {select(
          "model",
          model,
          setModel,
          [
            ...new Set(
              (models.data?.items ?? []).map((item) => item.profile_name),
            ),
          ].map((name) => ({ value: name, label: name })),
        )}
        {select(
          "prompt",
          prompt,
          setPrompt,
          (prompts.data?.items ?? []).flatMap((item) =>
            item.active_version_id
              ? [{ value: item.active_version_id, label: item.name }]
              : [],
          ),
        )}
        {failure ? (
          <p role="alert" className="text-app-danger">
            {failure}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
