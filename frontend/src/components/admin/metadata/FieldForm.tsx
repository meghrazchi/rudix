"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createMetadataField,
  updateMetadataField,
  type MetadataFieldResponse,
  type MetadataFieldType,
} from "@/lib/api/metadata";
import { invalidateAfterMutation } from "@/lib/api/query";

export const FIELD_TYPES = [
  "text",
  "select",
  "multi_select",
  "date",
  "boolean",
  "number",
] as const satisfies readonly MetadataFieldType[];

/** "Contract type" becomes "contract_type"; other alphabets give nothing. */
const toName = (label: string) =>
  label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");

/** Adds or changes one field that describes documents. */
export function FieldForm({
  field,
  onClose,
}: {
  field: MetadataFieldResponse | null;
  onClose: () => void;
}) {
  const t = useTranslations("adminMetadata");
  const queryClient = useQueryClient();
  const [label, setLabel] = useState(field?.display_name ?? "");
  // Follows the label until someone types a name of their own.
  const [ownName, setOwnName] = useState<string | null>(field?.name ?? null);
  const [type, setType] = useState<MetadataFieldType>(
    field?.field_type ?? "text",
  );
  const [choices, setChoices] = useState(
    (field?.allowed_values ?? []).join(", "),
  );
  const [description, setDescription] = useState(field?.description ?? "");
  const [isRequired, setIsRequired] = useState(field?.is_required ?? false);
  const [isFilterable, setIsFilterable] = useState(
    field?.is_filterable ?? true,
  );
  const [order, setOrder] = useState(String(field?.sort_order ?? 0));

  const name = ownName ?? toName(label);
  const isNameValid = /^[a-z0-9_]+$/.test(name);
  const hasChoices = type === "select" || type === "multi_select";
  const allowed = hasChoices
    ? choices
        .split(",")
        .map((choice) => choice.trim())
        .filter(Boolean)
    : null;
  const mutation = useMutation({
    mutationFn: async () => {
      const shared = {
        display_name: label.trim(),
        is_required: isRequired,
        is_filterable: isFilterable,
        description: description.trim() || null,
        sort_order: Number(order),
      };
      if (field) {
        await updateMetadataField(field.field_id, {
          ...shared,
          allowed_values: allowed ?? undefined,
        });
      } else {
        await createMetadataField({
          ...shared,
          name,
          field_type: type,
          allowed_values: allowed,
        });
      }
    },
    onSuccess: async () => {
      await invalidateAfterMutation(
        queryClient,
        field ? "metadata.field.update" : "metadata.field.create",
      );
      onClose();
    },
  });
  return (
    <FormDrawer
      title={t(field ? "form.editTitle" : "add")}
      submitLabel={t("form.save")}
      canSubmit={
        label.trim() !== "" &&
        isNameValid &&
        allowed?.length !== 0 &&
        /^\d+$/.test(order)
      }
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      <Field label={t("fields.label")} hint={t("form.labelHint")} required>
        <Input
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </Field>
      <Field
        label={t("fields.name")}
        hint={t(field ? "form.fixed" : "form.nameHint")}
        error={label.trim() && !isNameValid ? t("form.nameInvalid") : null}
        required
      >
        <Input
          dir="ltr"
          disabled={field !== null}
          value={name}
          onChange={(event) => setOwnName(event.target.value)}
        />
      </Field>
      <Field
        label={t("fields.type")}
        hint={field ? t("form.fixed") : undefined}
      >
        <Select
          disabled={field !== null}
          value={type}
          onChange={(event) => setType(event.target.value as MetadataFieldType)}
        >
          {FIELD_TYPES.map((value) => (
            <option key={value} value={value}>
              {t(`types.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      {hasChoices ? (
        <Field label={t("form.choices")} hint={t("form.choicesHint")} required>
          <Input
            value={choices}
            onChange={(event) => setChoices(event.target.value)}
          />
        </Field>
      ) : null}
      <Checkbox
        label={t("fields.required")}
        description={t("form.requiredHint")}
        checked={isRequired}
        onChange={(event) => setIsRequired(event.target.checked)}
      />
      <Checkbox
        label={t("fields.filterable")}
        description={t("form.filterableHint")}
        checked={isFilterable}
        onChange={(event) => setIsFilterable(event.target.checked)}
      />
      <Field label={t("fields.description")}>
        <Textarea
          rows={2}
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
      </Field>
      <Disclosure label={t("form.more")}>
        <Field label={t("fields.order")} hint={t("form.orderHint")}>
          <Input
            inputMode="numeric"
            value={order}
            onChange={(event) => setOrder(event.target.value)}
          />
        </Field>
      </Disclosure>
    </FormDrawer>
  );
}
