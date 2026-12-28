"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { useReportRouteError } from "@/components/errors/useReportRouteError";

export type RouteErrorVariant = "page" | "segment";

type RouteErrorFallbackProps = {
  error: Error & { digest?: string };
  reset: () => void;
  /**
   * "page": full screen, for public routes. "segment": an inline card that
   * keeps the app shell and navigation around it.
   */
  variant?: RouteErrorVariant;
};

const LINK_CLASS =
  "rounded-md border border-app-border px-4 py-2 text-sm font-semibold text-app-ink hover:bg-app-subtle";

export default function RouteErrorFallback({
  error,
  reset,
  variant = "page",
}: RouteErrorFallbackProps) {
  const t = useTranslations("errors");
  const locale = useLocale();
  useReportRouteError(error);

  const card = (
    <section className="border-app-border bg-app-surface w-full max-w-xl rounded-lg border p-8">
      <h1 className="text-app-ink text-2xl font-semibold">
        {t("routeBoundary.title")}
      </h1>
      <p className="text-app-ink-muted mt-3 text-sm">
        {t("routeBoundary.description")}
      </p>
      {error.digest ? (
        <p className="text-app-ink-subtle mt-2 text-xs">
          {t("routeBoundary.reference")}:{" "}
          <span className="font-mono font-semibold">{error.digest}</span>
        </p>
      ) : null}
      <div className="mt-6 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={reset}
          className="bg-app-accent hover:bg-app-accent-hover text-app-on-accent rounded-lg px-4 py-2 text-sm font-semibold"
        >
          {t("routeBoundary.retry")}
        </button>
        {variant === "segment" ? (
          <Link href="/chat" className={LINK_CLASS}>
            {t("routeBoundary.backToDashboard")}
          </Link>
        ) : (
          // Public routes always carry a locale prefix; a plain link keeps
          // the next-intl navigation helpers out of every route bundle.
          <Link href={`/${locale}`} className={LINK_CLASS}>
            {t("routeBoundary.backHome")}
          </Link>
        )}
      </div>
    </section>
  );

  if (variant === "segment") {
    return (
      <div role="alert" className="flex justify-center px-4 py-10">
        {card}
      </div>
    );
  }

  return (
    <main className="bg-app-subtle flex min-h-screen items-center justify-center px-6">
      {card}
    </main>
  );
}

/** The inline variant, for `error.tsx` files inside the signed-in app. */
export function SegmentRouteError(
  props: Omit<RouteErrorFallbackProps, "variant">,
) {
  return <RouteErrorFallback {...props} variant="segment" />;
}
