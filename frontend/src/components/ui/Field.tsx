"use client";

import { createContext, useContext, useId, type ReactNode } from "react";
import { useTranslations } from "next-intl";

type FieldContextValue = {
  id: string;
  describedBy: string | undefined;
  invalid: boolean;
  required: boolean;
};

const FieldContext = createContext<FieldContextValue | null>(null);

/** ARIA wiring a control inside a `Field` picks up on its own. */
export function useFieldControl(ownId?: string) {
  const field = useContext(FieldContext);
  if (!field) return { id: ownId };
  return {
    id: ownId ?? field.id,
    "aria-describedby": field.describedBy,
    "aria-invalid": field.invalid || undefined,
    "aria-required": field.required || undefined,
  };
}

export type FieldProps = {
  label: string;
  hint?: ReactNode;
  /** Validation message (already translated). */
  error?: string | null;
  required?: boolean;
  /** Keeps the label for screen readers only. */
  hideLabel?: boolean;
  /** One control: Input, Select or Textarea. */
  children: ReactNode;
};

/** Label, hint and error of one form control. */
export function Field({
  label,
  hint,
  error,
  required = false,
  hideLabel = false,
  children,
}: FieldProps) {
  const t = useTranslations("ui");
  const id = useId();
  const hintId = `${id}-hint`;
  const errorId = `${id}-error`;
  const describedBy =
    [hint ? hintId : null, error ? errorId : null].filter(Boolean).join(" ") ||
    undefined;
  return (
    <FieldContext.Provider
      value={{ id, describedBy, invalid: Boolean(error), required }}
    >
      <div>
        <label
          htmlFor={id}
          className={
            hideLabel
              ? "sr-only"
              : "text-app-ink mb-1.5 block text-sm font-medium"
          }
        >
          {label}
          {required ? (
            <span className="text-app-ink-subtle font-normal">
              {" "}
              ({t("required")})
            </span>
          ) : null}
        </label>
        {children}
        {hint ? (
          <p id={hintId} className="text-app-ink-subtle mt-1.5 text-sm">
            {hint}
          </p>
        ) : null}
        {error ? (
          <p
            id={errorId}
            role="alert"
            className="text-app-danger mt-1.5 text-sm"
          >
            {error}
          </p>
        ) : null}
      </div>
    </FieldContext.Provider>
  );
}
