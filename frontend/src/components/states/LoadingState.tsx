import { useTranslations } from "next-intl";

type LoadingStateProps = {
  title?: string;
  description?: string;
  compact?: boolean;
  className?: string;
};

export function LoadingState({
  title,
  description,
  compact = false,
  className,
}: LoadingStateProps) {
  const t = useTranslations("states");
  return (
    <section
      role="status"
      aria-live="polite"
      aria-label={t("loading.aria")}
      className={
        className ??
        `bg-app-subtle rounded-lg ${
          compact ? "px-3 py-2" : "px-4 py-4"
        } text-app-ink-muted text-sm`
      }
    >
      <div className="flex items-center gap-2">
        <span
          aria-hidden="true"
          className={`bg-app-accent/40 inline-block rounded-full ${compact ? "h-2 w-2" : "h-2.5 w-2.5"} animate-pulse`}
        />
        <p className={compact ? "font-medium" : "font-semibold"}>
          {title ?? t("loading.title")}
        </p>
      </div>
      {description ? <p className="ms-4 mt-1">{description}</p> : null}
    </section>
  );
}
