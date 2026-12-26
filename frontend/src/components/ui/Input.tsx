"use client";

import type {
  InputHTMLAttributes,
  Ref,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import clsx from "clsx";

import { useFieldControl } from "@/components/ui/Field";

const CONTROL_CLASS =
  "app-focus w-full rounded-lg border border-app-border-control bg-app-surface text-sm text-app-ink placeholder:text-app-ink-subtle disabled:cursor-not-allowed disabled:bg-app-subtle disabled:text-app-ink-subtle aria-invalid:border-app-danger";

export type InputProps = InputHTMLAttributes<HTMLInputElement> & {
  ref?: Ref<HTMLInputElement>;
};

/** Text input. Spread `register("name")` from React Hook Form onto it. */
export function Input({ id, className, type = "text", ...rest }: InputProps) {
  const field = useFieldControl(id);
  return (
    <input
      {...field}
      {...rest}
      type={type}
      className={clsx(CONTROL_CLASS, "h-9 px-3", className)}
    />
  );
}

export type SelectProps = SelectHTMLAttributes<HTMLSelectElement> & {
  ref?: Ref<HTMLSelectElement>;
};

/** Native select: works with the keyboard and on touch in every locale. */
export function Select({ id, className, ...rest }: SelectProps) {
  const field = useFieldControl(id);
  return (
    <select
      {...field}
      {...rest}
      className={clsx(CONTROL_CLASS, "h-9 ps-3 pe-8", className)}
    />
  );
}

export type TextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement> & {
  ref?: Ref<HTMLTextAreaElement>;
};

export function Textarea({ id, className, rows = 4, ...rest }: TextareaProps) {
  const field = useFieldControl(id);
  return (
    <textarea
      {...field}
      {...rest}
      rows={rows}
      className={clsx(CONTROL_CLASS, "px-3 py-2 leading-6", className)}
    />
  );
}
