"use client";

import Image from "next/image";
import { Link } from "@/i18n/navigation";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import type { AccountError } from "@/lib/api/auth-account";

// Shared frame of the signed-out account pages (0.9.0): same card as /login.
export function AccountShell({
  label,
  children,
  footer = true,
}: {
  label?: string;
  children: ReactNode;
  footer?: boolean;
}) {
  const t = useTranslations("authAccount.common");
  return (
    <div
      data-public-theme="system"
      className="rudix-public bg-site-canvas text-site-ink flex min-h-screen items-center justify-center bg-[radial-gradient(60%_45%_at_50%_0%,var(--site-accent-soft),transparent)] px-4 sm:px-6"
    >
      <main className="border-site-border bg-site-surface w-full max-w-xl rounded-3xl border p-7 shadow-[0_24px_60px_-32px_rgba(15,17,23,0.25)] md:p-9">
        <div className="mb-5 flex items-center gap-2">
          <Image
            src="/brand/rudix-mark.svg"
            alt={t("logoAlt")}
            width={18}
            height={18}
            className="h-[18px] w-[18px]"
          />
          <p className="text-site-ink-muted text-xs font-bold tracking-[0.18em] uppercase">
            {label ?? t("label")}
          </p>
        </div>
        {children}
        {footer ? (
          <p className="border-site-border mt-6 border-t pt-4 text-sm">
            <Link
              href="/login"
              className="text-site-ink-muted decoration-site-ink-subtle font-semibold underline"
            >
              {t("backToSignIn")}
            </Link>
          </p>
        ) : null}
      </main>
    </div>
  );
}

export function AccountHeading({
  title,
  description,
}: {
  title: string;
  description?: string;
}) {
  return (
    <>
      <h1 className="text-site-ink mb-2 text-3xl font-semibold tracking-tight">
        {title}
      </h1>
      {description ? (
        <p className="text-site-ink-muted mb-6 text-sm">{description}</p>
      ) : null}
    </>
  );
}

export function FieldError({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p role="alert" className="mt-1 text-xs text-rose-700 dark:text-rose-300">
      {message}
    </p>
  );
}

export const inputClassName =
  "border-site-border text-site-ink focus:border-site-accent focus:ring-site-accent/10 h-10 w-full rounded-lg border px-3 text-sm outline-none focus:ring-2";

export const primaryButtonClassName =
  "bg-site-accent text-site-on-accent hover:bg-site-accent-hover h-10 w-full cursor-pointer rounded-full px-5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-60";

export const primaryLinkClassName =
  "bg-site-accent text-site-on-accent hover:bg-site-accent-hover inline-flex h-10 items-center rounded-full px-5 text-sm font-semibold transition";

/** Rate-limit and generic errors, with the request id when the API gave one. */
export function AccountErrorNotice({ error }: { error: AccountError | null }) {
  const t = useTranslations("authAccount.common");
  if (!error) return null;
  const message =
    error.kind === "rate_limited"
      ? error.retryAfterSeconds
        ? t("rateLimited", { seconds: error.retryAfterSeconds })
        : t("rateLimitedNoTime")
      : t("genericError");
  return (
    <div
      role="alert"
      className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-300"
    >
      <p>{message}</p>
      {error.requestId ? (
        <p className="mt-1 text-xs opacity-80">
          {t("requestId", { id: error.requestId })}
        </p>
      ) : null}
    </div>
  );
}

export function SuccessNotice({ children }: { children: ReactNode }) {
  return (
    <p
      role="status"
      className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-300"
    >
      {children}
    </p>
  );
}
