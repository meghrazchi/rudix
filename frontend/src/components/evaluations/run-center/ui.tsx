"use client";

/** The few layout pieces of the run pages: a restyle changes this file only. */

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useRef, type ReactNode } from "react";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { buttonClass as uiButtonClass } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

export const inputClass =
  "app-focus border-app-border-control bg-app-surface text-app-ink w-full rounded-lg border px-3 py-1.5 text-sm";
export const buttonClass = uiButtonClass("secondary", "sm");
export const primaryClass = uiButtonClass("primary", "sm");
export const linkClass =
  "app-focus text-app-accent rounded text-sm font-medium hover:underline";

/** Owners and admins run, review, pin and schedule; everyone else reads. */
export function useCanManage(): boolean {
  const { state } = useAuthSession();
  const role = state.session?.role;
  return role === "owner" || role === "admin";
}

export function Page({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const t = useTranslations("evaluations.runCenter");
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 py-6 lg:px-8">
      <nav aria-label={t("nav.label")} className="flex flex-wrap gap-4">
        <Link className={linkClass} href="/evaluations">
          {t("nav.datasets")}
        </Link>
        <Link className={linkClass} href="/evaluations/runs">
          {t("nav.runs")}
        </Link>
        <Link className={linkClass} href="/evaluations/calibration">
          {t("nav.calibration")}
        </Link>
        <Link className={linkClass} href="/evaluations/schedules">
          {t("nav.schedules")}
        </Link>
      </nav>
      <PageHeader title={title} actions={actions} />
      {children}
    </div>
  );
}

/** A deletion is asked about before it happens. */
export function ConfirmDelete({
  question,
  pending,
  onConfirm,
  onCancel,
}: {
  question: string;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("evaluations.runCenter.confirm");
  const containerRef = useRef<HTMLDivElement | null>(null);
  useOverlayFocus({ isOpen: true, containerRef, onClose: onCancel });
  return (
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        ref={containerRef}
        role="alertdialog"
        aria-modal="true"
        aria-label={question}
        className="bg-app-surface w-full max-w-sm rounded-xl p-5"
      >
        <p className="mb-4 text-sm font-semibold">{question}</p>
        <div className="flex justify-end gap-2">
          <button type="button" className={buttonClass} onClick={onCancel}>
            {t("cancel")}
          </button>
          <button
            type="button"
            className={primaryClass}
            disabled={pending}
            onClick={onConfirm}
          >
            {t("delete")}
          </button>
        </div>
      </div>
    </div>
  );
}

export function Panel({
  title,
  children,
}: {
  title?: string;
  children: ReactNode;
}) {
  return (
    <section className="border-app-border rounded-xl border p-4">
      {title ? <h2 className="mb-2 text-sm font-semibold">{title}</h2> : null}
      {children}
    </section>
  );
}

export function Field({
  label,
  error,
  children,
}: {
  label: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {error ? (
        <span role="alert" className="text-xs font-semibold">
          {error}
        </span>
      ) : null}
    </label>
  );
}

export function DataTable({
  caption,
  headers,
  children,
}: {
  caption: string;
  headers: string[];
  children: ReactNode;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-app-border border-b">
            {headers.map((header) => (
              <th key={header} scope="col" className="px-2 py-1 font-medium">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Row({ children }: { children: ReactNode }) {
  return <tr className="border-app-border border-b align-top">{children}</tr>;
}

export function Cell({ children }: { children: ReactNode }) {
  return <td className="px-2 py-1">{children}</td>;
}

/** Loading, forbidden, rate limited, failed and empty, in one place. */
export function QueryGate({
  query,
  empty,
  emptyTitle,
  children,
}: {
  query: {
    isPending: boolean;
    isError: boolean;
    error: unknown;
    refetch: () => unknown;
  };
  empty?: boolean;
  emptyTitle?: string;
  children: ReactNode;
}) {
  if (query.isPending) {
    return <LoadingState compact />;
  }
  if (query.isError) {
    if (isForbiddenError(query.error)) {
      return (
        <ForbiddenState
          compact
          requestId={extractRequestIdFromError(query.error)}
        />
      );
    }
    return (
      <ErrorState
        compact
        error={query.error}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (empty) {
    return <EmptyState compact title={emptyTitle} />;
  }
  return <>{children}</>;
}

const ERROR_CODES = new Set([
  "cost_limit_unpriced_model",
  "requires_run_engine_v2",
  "executor_not_allowed",
  "cancel_not_supported",
  "retry_not_supported",
  "run_not_finished",
  "nothing_to_retry",
  "interval_too_short",
  "invalid_cron",
  "invalid_timezone",
  "schedule_limit_reached",
  "idempotency_key_reused",
]);

/** The message of a failed action; known codes are translated. */
export function ActionError({ error }: { error: unknown }) {
  const t = useTranslations("evaluations.runCenter.errorCodes");
  if (!error) {
    return null;
  }
  const code = isApiClientError(error) ? error.code : "";
  return (
    <p
      role="alert"
      className="border-app-border-control rounded border px-2 py-1 text-sm"
    >
      {ERROR_CODES.has(code) ? t(code) : getApiErrorMessage(error)}
    </p>
  );
}
