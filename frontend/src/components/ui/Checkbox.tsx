"use client";

import { useId, type InputHTMLAttributes, type Ref } from "react";

export type CheckboxProps = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "type" | "className"
> & {
  label: string;
  description?: string;
  /** Keeps the label for screen readers only (table rows). */
  hideLabel?: boolean;
  ref?: Ref<HTMLInputElement>;
};

export function Checkbox({
  label,
  description,
  hideLabel = false,
  id,
  ...rest
}: CheckboxProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const descriptionId = `${inputId}-description`;
  return (
    <div className="flex items-start gap-2.5">
      <input
        {...rest}
        id={inputId}
        type="checkbox"
        aria-describedby={description ? descriptionId : undefined}
        className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0 cursor-pointer disabled:cursor-not-allowed"
      />
      <div className={hideLabel ? "sr-only" : undefined}>
        <label htmlFor={inputId} className="text-app-ink block text-sm">
          {label}
        </label>
        {description ? (
          <p id={descriptionId} className="text-app-ink-subtle mt-0.5 text-sm">
            {description}
          </p>
        ) : null}
      </div>
    </div>
  );
}
