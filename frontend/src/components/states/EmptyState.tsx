import type { ReactNode } from "react";

import { useTranslations } from "next-intl";

type EmptyStateProps = {
  title?: string;
  description?: string;
  action?: ReactNode;
  compact?: boolean;
  className?: string;
};

export function EmptyState({
  title,
  description,
  action,
  compact = false,
  className,
}: EmptyStateProps) {
  const t = useTranslations("states");
  return (
    <section
      aria-label={t("empty.aria")}
      className={
        className ??
        `border-app-border rounded-lg border border-dashed ${
          compact ? "px-3 py-3" : "px-6 py-10 text-center"
        }`
      }
    >
      <p
        className={`${compact ? "text-sm" : "text-base"} text-app-ink font-medium`}
      >
        {title ?? t("empty.title")}
      </p>
      {description ? (
        <p className={`text-app-ink-muted mt-1 text-sm`}>{description}</p>
      ) : null}
      {action ? (
        <div className={compact ? "mt-2" : "mt-4"}>{action}</div>
      ) : null}
    </section>
  );
}
