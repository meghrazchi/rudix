import { useTranslations } from "next-intl";

import { RetryAction } from "@/components/states/RetryAction";

type NetworkErrorStateProps = {
  onRetry?: (() => void) | null;
  retryLabel?: string;
  compact?: boolean;
};

export function NetworkErrorState({
  onRetry,
  retryLabel,
  compact = false,
}: NetworkErrorStateProps) {
  const t = useTranslations("states");
  return (
    <section
      role="alert"
      aria-live="assertive"
      aria-label={t("network.aria")}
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
        {t("network.title")}
      </p>
      <p className="mt-1 text-sm">{t("network.description")}</p>
      <div className="mt-3 empty:hidden">
        <RetryAction onRetry={onRetry} label={retryLabel} />
      </div>
    </section>
  );
}
