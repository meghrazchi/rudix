import { useTranslations } from "next-intl";

import { RetryAction } from "@/components/states/RetryAction";
import { sanitizeRequestId } from "@/lib/forbidden";

type RateLimitStateProps = {
  title?: string;
  description?: string;
  requestId?: string | null;
  onRetry?: (() => void) | null;
  compact?: boolean;
  retryLabel?: string;
};

export function RateLimitState({
  title,
  description,
  requestId,
  onRetry,
  compact = false,
  retryLabel,
}: RateLimitStateProps) {
  const t = useTranslations("states");
  const safeRequestId = sanitizeRequestId(requestId ?? null);

  return (
    <section
      role="alert"
      aria-live="assertive"
      aria-label={t("rateLimit.aria")}
      className={`bg-app-warning-soft rounded-lg ${
        compact ? "px-3 py-2" : "px-4 py-4"
      } text-app-ink`}
    >
      <p
        className={
          compact
            ? "text-app-warning text-sm font-semibold"
            : "text-app-warning text-base font-semibold"
        }
      >
        {title ?? t("rateLimit.title")}
      </p>
      <p className="mt-1 text-sm">
        {description ?? t("rateLimit.description")}
      </p>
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
