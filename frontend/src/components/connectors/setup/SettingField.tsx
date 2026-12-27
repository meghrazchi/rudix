"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  fieldLabel,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import type { ProviderConfigSchemaField } from "@/lib/api/connector-providers";

export type SettingValue = string | boolean;

/** One setting of a source: its control follows from the schema. */
export function SettingField({
  providerKey,
  name,
  definition,
  required = false,
  value,
  onChange,
}: {
  providerKey: string;
  name: string;
  definition: ProviderConfigSchemaField;
  required?: boolean;
  value: SettingValue;
  onChange: (value: SettingValue) => void;
}) {
  const t = useTranslations("connectors.setup");
  const [isTouched, setIsTouched] = useState(false);
  // Texts are translated for the older sources; others bring their own.
  const text = (part: string) => {
    const key = `fields.${providerKey}.${name}.${part}`;
    return t.has(key) ? t(key) : undefined;
  };
  const label = text("label") ?? fieldLabel(name, definition);
  const description =
    text("description") ?? definition.description ?? undefined;

  if (definition.type === "boolean") {
    return (
      <Checkbox
        label={label}
        description={description}
        checked={Boolean(value)}
        onChange={(event) => onChange(event.target.checked)}
      />
    );
  }

  const problem = validateConfigField(name, definition, value, required);
  const control = {
    value: String(value),
    onBlur: () => setIsTouched(true),
  };
  return (
    <Field
      label={label}
      hint={
        definition.type === "array"
          ? [description, t("listHint")].filter(Boolean).join(" ")
          : description
      }
      required={required}
      error={
        problem && isTouched
          ? t(`validation.${problem}`, {
              min: definition.minimum ?? "",
              max: definition.maximum ?? "",
            })
          : null
      }
    >
      {definition.enum ? (
        <Select {...control} onChange={(event) => onChange(event.target.value)}>
          {definition.enum.map((option) => (
            <option key={option} value={option}>
              {text(`options.${option}`) ?? option.replace(/_/g, " ")}
            </option>
          ))}
        </Select>
      ) : definition.type === "array" ? (
        <Textarea
          {...control}
          rows={2}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <Input
          {...control}
          inputMode={definition.type === "integer" ? "numeric" : undefined}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Field>
  );
}
