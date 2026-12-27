import { useTranslations } from "next-intl";

import { NetworkErrorState } from "@/components/states/NetworkErrorState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { RetryAction } from "@/components/states/RetryAction";
import {
  getApiErrorMessage,
  hasStandardMessage,
  isApiClientError,
} from "@/lib/api/errors";
import { extractRequestIdFromError, sanitizeRequestId } from "@/lib/forbidden";

type ErrorStateProps = {
  title?: string;
  description?: string;
  error?: unknown;
  requestId?: string | null;
  onRetry?: (() => void) | null;
  retryLabel?: string;
  compact?: boolean;
};

function resolveTitle(params: {
  title?: string;
  error?: unknown;
  t: (key: string) => string;
}): string {
  if (params.title) {
    return params.title;
  }

  if (isApiClientError(params.error)) {
    if (params.error.status === 409) {
      return params.t("error.conflict");
    }
    if (params.error.status === 401) {
      return params.t("error.invalidSession");
    }
  }

  return params.t("error.unableToLoad");
}

const KNOWN_STATUSES = [401, 403, 404, 409, 413, 415, 503] as const;

/**
 * The words for an error. The standard texts of the API client are English, so
 * they are translated here; an error that brings its own words keeps them. A
 * failed schema check or a TypeError is for developers and never shown.
 */
function describeError(
  error: unknown,
  t: ReturnType<typeof useTranslations<"states">>,
): string {
  if (!isApiClientError(error)) {
    const ownWords =
      error instanceof Error && error.name === "Error" ? error.message : "";
    return ownWords || t("error.messages.unexpected");
  }
  if (!hasStandardMessage(error)) return getApiErrorMessage(error);
  if (error.code === "feature_not_available") {
    return t("error.messages.feature_not_available");
  }
  if (error.code === "plan_limit_exceeded") {
    return t("error.messages.plan_limit_exceeded");
  }
  const status = KNOWN_STATUSES.find((known) => known === error.status);
  return t(`error.messages.${status ?? "server"}`);
}

export function ErrorState({
  title,
  description,
  error,
  requestId,
  onRetry,
  retryLabel,
  compact = false,
}: ErrorStateProps) {
  const t = useTranslations("states");
  if (isApiClientError(error) && error.status === 0) {
    return (
      <NetworkErrorState
        onRetry={onRetry}
        retryLabel={retryLabel}
        compact={compact}
      />
    );
  }

  if (isApiClientError(error) && error.status === 429) {
    return (
      <RateLimitState
        title={title}
        description={description}
        requestId={requestId ?? extractRequestIdFromError(error)}
        onRetry={onRetry}
        retryLabel={retryLabel}
        compact={compact}
      />
    );
  }

  const resolvedTitle = resolveTitle({ title, error, t });
  const resolvedDescription = description ?? describeError(error, t);
  const safeRequestId = sanitizeRequestId(
    requestId ?? extractRequestIdFromError(error),
  );

  return (
    <section
      role="alert"
      aria-live="assertive"
      aria-label={t("error.aria")}
      className={`bg-app-danger-soft rounded-lg ${
        compact ? "px-3 py-2" : "px-4 py-4"
      } text-app-ink`}
    >
      <p
        className={
          compact
            ? "text-app-danger text-sm font-semibold"
            : "text-app-danger text-base font-semibold"
        }
      >
        {resolvedTitle}
      </p>
      <p className="mt-1 text-sm">{resolvedDescription}</p>
      {safeRequestId ? (
        <p className="text-app-ink-muted mt-2 text-sm">
          {t("traceId")} <span className="font-semibold">{safeRequestId}</span>
        </p>
      ) : null}
      <div className="mt-3 empty:hidden">
        <RetryAction onRetry={onRetry} label={retryLabel} />
      </div>
    </section>
  );
}
