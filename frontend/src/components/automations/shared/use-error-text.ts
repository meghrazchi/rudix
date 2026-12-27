"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";

/** Refusals of the server these pages can say in words (T7 and T10). */
const KNOWN = [
  "automations_disabled",
  "recipe_not_allowed",
  "automation_not_found",
  "revision_conflict",
  "run_active",
  "settings_invalid",
  "interval_too_short",
  "scope_empty",
  "rate_limited",
  "budget_reached",
  "automation_paused",
  "paused_by_admin",
  "idempotency_conflict",
  "result_not_found",
  "result_hidden",
  "result_empty",
  "owner_active",
  "already_yours",
] as const;

/** One extra value of a refusal, such as `limit` or `run_id`. */
export function errorDetail(error: unknown, name: string): unknown {
  const details = isApiClientError(error) ? error.details : null;
  return details && typeof details === "object"
    ? (details as Record<string, unknown>)[name]
    : undefined;
}

export const hasCode = (error: unknown, code: string): boolean =>
  isApiClientError(error) && error.code === code;

/** Text of a failed action, or null without one. */
export function useErrorText(): (error: unknown) => string | null {
  const t = useTranslations("automations.errors");
  return useCallback(
    (error: unknown) => {
      if (!error) return null;
      if (hasCode(error, "automation_limit_reached")) {
        const limit = Number(errorDetail(error, "limit"));
        return errorDetail(error, "scope") === "person"
          ? t("limitPerson", { limit })
          : t("limitOrganization", { limit });
      }
      const code = KNOWN.find((known) => hasCode(error, known));
      return code ? t(code) : getApiErrorMessage(error);
    },
    [t],
  );
}
