"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";

type Range = { min: number; max: number; step?: number };

/** The number in a text field: null when empty, undefined when not allowed. */
export function readNumber(
  text: string,
  { min, max, step = 1 }: Range,
): number | null | undefined {
  if (!text.trim()) return null;
  const value = Number(text);
  const allowed =
    value >= min && value <= max && (step < 1 || Number.isInteger(value));
  return allowed ? value : undefined;
}

/** A number with its limits; says so when the value is outside of them. */
export function NumberField({
  label,
  hint,
  value,
  onChange,
  required = false,
  disabled,
  placeholder,
  error,
  ...range
}: Range & {
  label: string;
  hint?: ReactNode;
  value: string;
  onChange: (value: string) => void;
  /** An empty field is an error. */
  required?: boolean;
  disabled?: boolean;
  placeholder?: string;
  /** A message of the form that is more important than the limits. */
  error?: string | null;
}) {
  const t = useTranslations("adminKit");
  const read = readNumber(value, range);
  const wrong = read === undefined || (required && read === null);
  return (
    <Field
      label={label}
      hint={hint}
      error={
        error ??
        (wrong ? t("numberRange", { min: range.min, max: range.max }) : null)
      }
    >
      <Input
        type="number"
        dir="ltr"
        inputMode={range.step && range.step < 1 ? "decimal" : "numeric"}
        min={range.min}
        max={range.max}
        step={range.step ?? 1}
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}
