"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useFieldArray, useForm } from "react-hook-form";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import { useChangeError, useFieldError } from "@/components/protect/parts";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import {
  createScopeLabel,
  getScopeLabel,
  updateScopeLabel,
} from "@/lib/api/content-protection";
import { listMetadataFields } from "@/lib/api/metadata";
import { protectKeys } from "@/lib/api/protect-keys";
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
  const changeError = useChangeError();
  const fieldError = useFieldError();
  const queryClient = useQueryClient();
  const fields = useQuery({
    queryKey: protectKeys.metadataFields,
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
      queryClient.setQueryData(protectKeys.scopeLabel(saved.id), saved);
      await queryClient.invalidateQueries({
        queryKey: protectKeys.scopeLabels,
      });
      onClose();
    },
  });
  const options = (fields.data?.items ?? []).map((item) => ({
    id: item.field_id,
    name: item.display_name,
  }));

  return (
    <FormDrawer
      title={t(label ? "scopes.edit" : "scopes.create")}
      submitLabel={common("save")}
      canSubmit
      pending={save.isPending}
      error={changeError(save.error)}
      onSubmit={() => void form.handleSubmit((values) => save.mutate(values))()}
      onClose={onClose}
    >
      <Field
        label={t("scopes.displayName")}
        error={fieldError(errors.display_name?.message)}
      >
        <Input {...form.register("display_name")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label={t("scopes.type")}
          hint={t("scopes.typeHint")}
          error={fieldError(errors.scope_type?.message)}
        >
          <>
            <Input
              {...form.register("scope_type")}
              list="scope-types"
              disabled={label !== null}
            />
            <datalist id="scope-types">
              {COMMON_TYPES.map((type) => (
                <option key={type} value={type} />
              ))}
            </datalist>
          </>
        </Field>
        <Field
          label={t("scopes.value")}
          hint={t("scopes.valueHint")}
          error={fieldError(errors.scope_value?.message)}
        >
          <Input {...form.register("scope_value")} disabled={label !== null} />
        </Field>
      </div>
      {label ? (
        <p className="text-app-ink-muted text-sm">
          {t("scopes.usedBy", {
            collections: label.collection_count,
            sources: label.external_source_ids.length,
          })}
        </p>
      ) : null}
      <Disclosure
        label={t("scopes.rules")}
        defaultOpen={rules.fields.length > 0}
      >
        <div className="space-y-3">
          <p className="text-app-ink-subtle text-sm">
            {fields.error
              ? t("scopes.fieldsUnavailable")
              : t("scopes.rulesHint")}
          </p>
          {rules.fields.map((rule, index) => (
            <div key={rule.id} className="flex flex-wrap items-end gap-2">
              <Field
                label={t("scopes.field")}
                error={fieldError(
                  errors.metadata_rules?.[index]?.field_id?.message,
                )}
              >
                <Select {...form.register(`metadata_rules.${index}.field_id`)}>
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
                </Select>
              </Field>
              <Field
                label={t("scopes.matchValue")}
                error={fieldError(
                  errors.metadata_rules?.[index]?.match_value?.message,
                )}
              >
                <Input
                  {...form.register(`metadata_rules.${index}.match_value`)}
                />
              </Field>
              <Button onClick={() => rules.remove(index)}>
                {common("remove")}
              </Button>
            </div>
          ))}
          <Button
            disabled={options.length === 0}
            onClick={() => rules.append({ field_id: "", match_value: "" })}
          >
            {t("scopes.addRule")}
          </Button>
        </div>
      </Disclosure>
      {label ? (
        <Checkbox label={t("scopes.active")} {...form.register("is_active")} />
      ) : null}
    </FormDrawer>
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
    queryKey: protectKeys.scopeLabel(labelId ?? "new"),
    queryFn: () => getScopeLabel(labelId as string),
    enabled: labelId !== null,
  });
  if (!labelId) return <LabelForm label={null} onClose={onClose} />;
  if (query.data) return <LabelForm label={query.data} onClose={onClose} />;
  return (
    <Drawer open title={t("edit")} onClose={onClose}>
      <SectionState
        isLoading={!query.error}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {null}
      </SectionState>
    </Drawer>
  );
}
