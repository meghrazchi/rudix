"use client";

import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { isApiClientError } from "@/lib/api/errors";

/** Codes of the server that have their own words here. */
const CODES = [
  "fields_not_valid",
  "settings_not_valid",
  "key_refused",
  "key_not_allowed",
  "key_check_failed",
  "source_unavailable",
  "source_busy",
] as const;

/** Why the key was not saved: our words, then what the server knows. */
export function KeySignInError({ error }: { error: unknown }) {
  const t = useTranslations("connectors.setup.key");
  const code = isApiClientError(error)
    ? CODES.find((known) => known === error.code)
    : undefined;
  if (!code) {
    return <ErrorState compact title={t("errorTitle")} error={error} />;
  }
  return (
    <div role="alert" className="text-sm">
      <p className="text-app-danger">{t(`errors.${code}`)}</p>
      {code.startsWith("source_") ? null : (
        <p dir="auto" className="text-app-ink-muted mt-0.5">
          {(error as Error).message}
        </p>
      )}
    </div>
  );
}
