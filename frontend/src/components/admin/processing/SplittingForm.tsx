"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import {
  toConfig,
  toDraft,
  wrongFields,
  type SplittingDraft,
  type SplittingField,
} from "@/components/admin/processing/splitting";
import { SplittingPreview } from "@/components/admin/processing/SplittingPreview";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import {
  createChunkingProfile,
  updateChunkingProfile,
} from "@/lib/api/chunking-profiles";
import { getApiErrorMessage } from "@/lib/api/errors";
import type {
  ChunkingProfile,
  ChunkingStrategyCatalog,
} from "@/lib/schemas/chunking-profiles";

/** Adds or changes a way to split documents, with a test on a text. */
export function SplittingForm({
  profile,
  catalog,
  isFirst,
  onClose,
  onSaved,
}: {
  profile: ChunkingProfile | null;
  catalog: ChunkingStrategyCatalog;
  /** The first profile starts as the default. */
  isFirst: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminProcessing.splitting");
  const [draft, setDraft] = useState(() =>
    toDraft(profile, catalog.default_config, {
      name: isFirst ? t("firstName") : "",
      isDefault: isFirst,
    }),
  );
  const [touched, setTouched] = useState<ReadonlySet<string>>(new Set());
  const set = (change: Partial<SplittingDraft>) => {
    setDraft((current) => ({ ...current, ...change }));
    setTouched((fields) => new Set([...fields, ...Object.keys(change)]));
  };
  const wrong = wrongFields(draft);
  const errorOf = (field: SplittingField) =>
    wrong.has(field) && touched.has(field) ? t(`errors.${field}`) : null;
  const config = toConfig(draft, profile?.config.strategy_options ?? {});
  const strategy = catalog.strategies.find(
    (item) => item.name === draft.strategy,
  );
  const mutation = useMutation({
    mutationFn: async () => {
      const request = {
        name: draft.name.trim(),
        config,
        set_as_default: draft.isDefault,
      };
      if (profile) await updateChunkingProfile(profile.profile_id, request);
      else await createChunkingProfile(request);
    },
    onSuccess: onSaved,
  });
  const text = (
    field: SplittingField | "language",
    options: { hint?: string; required?: boolean; numeric?: boolean } = {},
  ) => (
    <Field
      label={t(`fields.${field}`)}
      hint={options.hint}
      required={options.required}
      error={field === "language" ? null : errorOf(field)}
    >
      <Input
        value={draft[field]}
        inputMode={options.numeric ? "numeric" : undefined}
        onChange={(event) => set({ [field]: event.target.value })}
      />
    </Field>
  );
  return (
    <FormDrawer
      title={profile ? t("editTitle") : t("add")}
      submitLabel={t("save")}
      canSubmit={wrong.size === 0}
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      {text("name", { required: true })}
      <Field
        label={t("fields.strategy")}
        hint={
          strategy
            ? `${strategy.description} ${t("bestFor", {
                list: strategy.suitable_for.join(", "),
              })}`
            : undefined
        }
      >
        <Select
          value={draft.strategy}
          onChange={(event) => set({ strategy: event.target.value })}
        >
          {strategy ? null : (
            <option value={draft.strategy}>{draft.strategy}</option>
          )}
          {catalog.strategies.map((item) => (
            <option key={item.name} value={item.name}>
              {item.display_name}
            </option>
          ))}
        </Select>
      </Field>
      {text("size", { hint: t("sizeHint"), required: true, numeric: true })}
      {text("overlap", {
        hint: t("overlapHint"),
        required: true,
        numeric: true,
      })}
      <Checkbox
        label={t("useAsDefault")}
        description={t("useAsDefaultHint")}
        checked={draft.isDefault}
        // The default is changed by choosing another one.
        disabled={profile?.is_default}
        onChange={(event) => set({ isDefault: event.target.checked })}
      />
      <Disclosure label={t("moreOptions")}>
        <div className="space-y-5">
          {text("minimum", { hint: t("minimumHint"), numeric: true })}
          {text("language", { hint: t("languageHint") })}
        </div>
      </Disclosure>
      <Disclosure label={t("preview.title")}>
        <SplittingPreview config={wrong.size === 0 ? config : null} />
      </Disclosure>
    </FormDrawer>
  );
}
