"use client";

import { useCallback, useEffect, useId, useRef, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { protectErrorKey } from "@/components/protect/errors";
import { buttonClass } from "@/components/ui/Button";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import type { Severity } from "@/lib/schemas/ai-security";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

// Small pieces every screen of the Protect area shares (1.9.0, R19-10).

export const PRIMARY_BUTTON = buttonClass("primary");
export const SECONDARY_BUTTON = buttonClass("secondary", "sm");
export const INPUT =
  "w-full rounded-lg border border-app-border-control bg-app-surface px-3 py-2 text-sm text-app-ink focus-visible:ring-2 focus-visible:ring-app-accent focus-visible:outline-none disabled:bg-app-subtle";
const MUTED = "text-sm text-app-ink-muted";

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
      className="border-app-border bg-app-surface rounded-xl border p-5"
    >
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={id} className="text-app-ink text-base font-semibold">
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
      className="border-app-warning/30 bg-app-warning-soft text-app-warning rounded-lg border px-3 py-2 text-sm"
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
    <p role="alert" className="text-app-danger text-sm">
      {t(protectErrorKey(error))}
    </p>
  );
}

const SEVERITY_STYLE: Record<Severity, string> = {
  low: "border-app-border bg-app-subtle text-app-ink-muted",
  medium: "border-app-warning/30 bg-app-warning-soft text-app-warning",
  high: "border-app-danger/30 bg-app-danger-soft text-app-danger",
  critical: "border-app-danger bg-app-danger text-app-on-accent",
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
        <p id={`${id}-hint`} className="text-app-ink-muted text-xs">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="text-app-danger text-xs">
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
    <label className="text-app-ink-muted text-xs font-semibold">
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
      className={`bg-app-overlay fixed inset-0 z-50 flex ${
        drawer ? "justify-end" : "items-center justify-center p-4"
      }`}
    >
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
        className={`bg-app-surface text-app-ink w-full overflow-y-auto p-6 shadow-xl ${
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
