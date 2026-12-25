"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useFieldArray, useForm } from "react-hook-form";

import {
  Field,
  FormActions,
  INPUT,
  Overlay,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import {
  createScopeLabel,
  getScopeLabel,
  updateScopeLabel,
} from "@/lib/api/content-protection";
import { listMetadataFields } from "@/lib/api/metadata";
import { queryKeys } from "@/lib/api/query";
import type { ScopeLabelDetail } from "@/lib/schemas/content-protection";
import {
  scopeLabelFormSchema,
  type ScopeLabelFormValues,
} from "@/lib/schemas/protect-forms";

const COMMON_TYPES = ["customer", "department", "project", "region"];

function LabelForm({
  label,
  onClose,
}: {
  label: ScopeLabelDetail | null;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const common = useTranslations("common");
  const queryClient = useQueryClient();
  const fields = useQuery({
    queryKey: queryKeys.protect.metadataFields,
    queryFn: () => listMetadataFields(),
    retry: false,
  });
  const form = useForm<ScopeLabelFormValues>({
    resolver: zodResolver(scopeLabelFormSchema),
    defaultValues: label ?? {
      scope_type: "customer",
      scope_value: "",
      display_name: "",
      is_active: true,
      metadata_rules: [],
    },
  });
  const rules = useFieldArray({
    control: form.control,
    name: "metadata_rules",
  });
  const { errors } = form.formState;
  const save = useMutation({
    mutationFn: ({ is_active, ...values }: ScopeLabelFormValues) =>
      label
        ? updateScopeLabel(label.id, {
            is_active,
            display_name: values.display_name,
            metadata_rules: values.metadata_rules,
          })
        : createScopeLabel(values),
    onSuccess: async (saved) => {
      queryClient.setQueryData(queryKeys.protect.scopeLabel(saved.id), saved);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.protect.scopeLabels,
      });
      onClose();
    },
  });
  const options = (fields.data?.items ?? []).map((item) => ({
    id: item.field_id,
    name: item.display_name,
  }));

  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
    >
      <Field
        label={t("scopes.displayName")}
        error={errors.display_name?.message}
      >
        {(control) => (
          <input
            {...control}
            {...form.register("display_name")}
            className={INPUT}
          />
        )}
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label={t("scopes.type")}
          hint={t("scopes.typeHint")}
          error={errors.scope_type?.message}
        >
          {(control) => (
            <>
              <input
                {...control}
                {...form.register("scope_type")}
                list="scope-types"
                disabled={label !== null}
                className={INPUT}
              />
              <datalist id="scope-types">
                {COMMON_TYPES.map((type) => (
                  <option key={type} value={type} />
                ))}
              </datalist>
            </>
          )}
        </Field>
        <Field
          label={t("scopes.value")}
          hint={t("scopes.valueHint")}
          error={errors.scope_value?.message}
        >
          {(control) => (
            <input
              {...control}
              {...form.register("scope_value")}
              disabled={label !== null}
              className={INPUT}
            />
          )}
        </Field>
      </div>
      {label ? (
        <p className="text-sm text-[#5f5b72]">
          {t("scopes.usedBy", {
            collections: label.collection_count,
            sources: label.external_source_ids.length,
          })}
        </p>
      ) : null}
      <fieldset className="space-y-2">
        <legend className="text-sm font-semibold">{t("scopes.rules")}</legend>
        <p className="text-xs text-[#5f5b72]">
          {fields.error ? t("scopes.fieldsUnavailable") : t("scopes.rulesHint")}
        </p>
        {rules.fields.map((rule, index) => (
          <div key={rule.id} className="flex flex-wrap items-end gap-2">
            <Field
              label={t("scopes.field")}
              error={errors.metadata_rules?.[index]?.field_id?.message}
            >
              {(control) => (
                <select
                  {...control}
                  {...form.register(`metadata_rules.${index}.field_id`)}
                  className={INPUT}
                >
                  <option value="">{t("scopes.chooseField")}</option>
                  {options.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.name}
                    </option>
                  ))}
                  {rule.field_id &&
                  !options.some((option) => option.id === rule.field_id) ? (
                    <option value={rule.field_id}>{t("common.unknown")}</option>
                  ) : null}
                </select>
              )}
            </Field>
            <Field
              label={t("scopes.matchValue")}
              error={errors.metadata_rules?.[index]?.match_value?.message}
            >
              {(control) => (
                <input
                  {...control}
                  {...form.register(`metadata_rules.${index}.match_value`)}
                  className={INPUT}
                />
              )}
            </Field>
            <button
              type="button"
              className={SECONDARY_BUTTON}
              onClick={() => rules.remove(index)}
            >
              {common("remove")}
            </button>
          </div>
        ))}
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={options.length === 0}
          onClick={() => rules.append({ field_id: "", match_value: "" })}
        >
          {t("scopes.addRule")}
        </button>
      </fieldset>
      {label ? (
        <label className="flex items-center gap-2 text-sm font-semibold">
          <input type="checkbox" {...form.register("is_active")} />
          {t("scopes.active")}
        </label>
      ) : null}
      <FormActions
        pending={save.isPending}
        error={save.error}
        onCancel={onClose}
      />
    </form>
  );
}

export function ScopeLabelDialog({
  labelId,
  onClose,
}: {
  labelId: string | null;
  onClose: () => void;
}) {
  const t = useTranslations("protect.scopes");
  const query = useQuery({
    queryKey: queryKeys.protect.scopeLabel(labelId ?? "new"),
    queryFn: () => getScopeLabel(labelId as string),
    enabled: labelId !== null,
  });
  return (
    <Overlay title={labelId ? t("edit") : t("create")} onClose={onClose}>
      {labelId ? (
        <QueryView query={query}>
          {(label) => <LabelForm label={label} onClose={onClose} />}
        </QueryView>
      ) : (
        <LabelForm label={null} onClose={onClose} />
      )}
    </Overlay>
  );
}
