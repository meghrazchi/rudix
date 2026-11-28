"use client";

import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { retryAfterSeconds } from "@/lib/api/bots";
import { isApiClientError } from "@/lib/api/errors";
import { extractRequestIdFromError } from "@/lib/forbidden";

type AdminQueryErrorProps = {
  error: unknown;
  onRetry: () => void;
  compact?: boolean;
};

/** Forbidden, rate-limited (with retry-after), or generic error for an admin query. */
export function AdminQueryError({
  error,
  onRetry,
  compact = true,
}: AdminQueryErrorProps) {
  const t = useTranslations("adminBots.states");
  const requestId = extractRequestIdFromError(error);
  if (isApiClientError(error) && error.status === 403) {
    return (
      <ForbiddenState
        compact={compact}
        title={t("forbiddenTitle")}
        description={t("forbiddenDescription")}
        requestId={requestId}
      />
    );
  }
  if (isApiClientError(error) && error.status === 429) {
    const seconds = retryAfterSeconds(error);
    return (
      <RateLimitState
        compact={compact}
        description={
          seconds !== null
            ? t("rateLimitedRetryAfter", { seconds })
            : t("rateLimited")
        }
        requestId={requestId}
        onRetry={onRetry}
        retryLabel={t("retry")}
      />
    );
  }
  return (
    <ErrorState
      compact={compact}
      title={t("errorTitle")}
      error={error}
      onRetry={onRetry}
      retryLabel={t("retry")}
    />
  );
}
