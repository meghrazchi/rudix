"use client";

import { useCallback, useEffect, useId, useRef, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { protectErrorKey } from "@/components/protect/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import type { Severity } from "@/lib/schemas/ai-security";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

// Small pieces every screen of the Protect area shares (1.9.0, R19-10).

export const PRIMARY_BUTTON =
  "rounded-lg bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white hover:bg-[#2b1fa8] disabled:cursor-not-allowed disabled:opacity-60";
export const SECONDARY_BUTTON =
  "rounded-lg border border-[#d2cee6] bg-white px-3 py-1.5 text-sm font-semibold text-[#3e376f] hover:bg-[#f5f3ff] disabled:cursor-not-allowed disabled:opacity-60";
export const INPUT =
  "w-full rounded-lg border border-[#8f8aa8] bg-white px-3 py-2 text-sm text-[#2a2640] focus-visible:ring-2 focus-visible:ring-[#3525cd] focus-visible:outline-none disabled:bg-[#f5f4fa]";
const MUTED = "text-sm text-[#5f5b72]";

export function Card({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <section
      aria-labelledby={id}
      className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm"
    >
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={id} className="text-lg font-bold text-[#2a2640]">
            {title}
          </h2>
          {description ? (
            <p className={`mt-1 max-w-3xl ${MUTED}`}>{description}</p>
          ) : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function Note({ children }: { children: ReactNode }) {
  return (
    <p
      role="note"
      className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
    >
      {children}
    </p>
  );
}

type LoadedQuery<T> = {
  data: T | undefined;
  error: unknown;
  refetch: () => unknown;
};

/** Loading, forbidden, and error states; `children` renders the data. */
export function QueryView<T>({
  query,
  children,
}: {
  query: LoadedQuery<T>;
  children: (data: T) => ReactNode;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (isForbiddenError(query.error)) {
    return (
      <ForbiddenState
        compact
        requestId={extractRequestIdFromError(query.error)}
      />
    );
  }
  if (query.error) {
    return (
      <ErrorState error={query.error} onRetry={() => void query.refetch()} />
    );
  }
  return <SkeletonBlock rows={5} />;
}

/** A failed change, in words of ours: never a message from the backend. */
export function MutationError({ error }: { error: unknown }) {
  const t = useTranslations("protect.errors");
  if (!error) return null;
  return (
    <p role="alert" className="text-sm text-rose-700">
      {t(protectErrorKey(error))}
    </p>
  );
}

const SEVERITY_STYLE: Record<Severity, string> = {
  low: "border-slate-300 bg-slate-50 text-slate-700",
  medium: "border-amber-300 bg-amber-50 text-amber-900",
  high: "border-orange-300 bg-orange-50 text-orange-900",
  critical: "border-rose-300 bg-rose-50 text-rose-900",
};

export function Badge({
  children,
  tone = "low",
}: {
  children: ReactNode;
  tone?: Severity;
}) {
  return (
    <span
      className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold whitespace-nowrap ${SEVERITY_STYLE[tone]}`}
    >
      {children}
    </span>
  );
}

export type ControlProps = {
  id: string;
  "aria-invalid": boolean;
  "aria-describedby": string | undefined;
};

/** Label, hint, and error of one control; `error` is a validation key. */
export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  children: (control: ControlProps) => ReactNode;
}) {
  const id = useId();
  const t = useTranslations("protect.validation");
  const described = [hint && `${id}-hint`, error && `${id}-error`]
    .filter(Boolean)
    .join(" ");
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-semibold">
        {label}
      </label>
      {children({
        id,
        "aria-invalid": Boolean(error),
        "aria-describedby": described || undefined,
      })}
      {hint ? (
        <p id={`${id}-hint`} className="text-xs text-[#5f5b72]">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-rose-700">
          {t.has(error) ? t(error) : t("invalid")}
        </p>
      ) : null}
    </div>
  );
}

/** A labelled filter; the empty value means "all". */
export function SelectFilter({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: ReadonlyArray<readonly [value: string, label: string]>;
  onChange: (value: string) => void;
}) {
  const t = useTranslations("protect.common");
  return (
    <label className="text-xs font-semibold text-[#5f5b72]">
      {label}
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={`mt-1 block ${INPUT}`}
      >
        <option value="">{t("all")}</option>
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Modal panel: a centred dialog, or a drawer at the end of the line. */
export function Overlay({
  title,
  drawer = false,
  onClose,
  children,
}: {
  title: string;
  drawer?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useTranslations("common");
  const id = useId();
  const containerRef = useRef<HTMLDivElement | null>(null);
  // A new `onClose` on every render of the page must not move the focus again:
  // a list that refreshes would take it away from someone who is typing.
  const latestClose = useRef(onClose);
  useEffect(() => {
    latestClose.current = onClose;
  }, [onClose]);
  const close = useCallback(() => latestClose.current(), []);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });
  return (
    <div
      className={`fixed inset-0 z-50 flex bg-black/40 ${
        drawer ? "justify-end" : "items-center justify-center p-4"
      }`}
    >
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
        className={`w-full overflow-y-auto bg-white p-6 text-[#2a2640] shadow-xl ${
          drawer ? "h-full max-w-2xl" : "max-h-full max-w-2xl rounded-2xl"
        }`}
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 id={id} className="text-xl font-bold">
            {title}
          </h2>
          <button type="button" onClick={onClose} className={SECONDARY_BUTTON}>
            {t("close")}
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Save and cancel of a dialog form. */
export function FormActions({
  pending,
  error,
  onCancel,
}: {
  pending: boolean;
  error: unknown;
  onCancel: () => void;
}) {
  const t = useTranslations("common");
  return (
    <div className="space-y-3 pt-2">
      <MutationError error={error} />
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className={SECONDARY_BUTTON}>
          {t("cancel")}
        </button>
        <button type="submit" disabled={pending} className={PRIMARY_BUTTON}>
          {pending ? t("loading") : t("save")}
        </button>
      </div>
    </div>
  );
}
