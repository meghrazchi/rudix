"use client";

import { useId } from "react";
import clsx from "clsx";

export type SwitchProps = {
  label: string;
  description?: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
};

/** On/off setting that applies at once. Use a Checkbox inside a saved form. */
export function Switch({
  label,
  description,
  checked,
  onCheckedChange,
  disabled = false,
}: SwitchProps) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <span id={`${id}-label`} className="text-app-ink block text-sm">
          {label}
        </span>
        {description ? (
          <p
            id={`${id}-description`}
            className="text-app-ink-subtle mt-0.5 text-sm"
          >
            {description}
          </p>
        ) : null}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={`${id}-label`}
        aria-describedby={description ? `${id}-description` : undefined}
        disabled={disabled}
        onClick={() => onCheckedChange(!checked)}
        className={clsx(
          "app-focus relative inline-flex h-6 w-10 shrink-0 items-center rounded-full p-0.5 transition-colors disabled:cursor-not-allowed disabled:opacity-50",
          checked ? "bg-app-accent justify-end" : "bg-app-border-control",
        )}
      >
        <span
          aria-hidden="true"
          className="bg-app-surface block h-5 w-5 rounded-full"
        />
      </button>
    </div>
  );
}
