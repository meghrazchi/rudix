import Link from "next/link";
import { useTranslations } from "next-intl";

import { buttonClass } from "@/components/ui/Button";
import { getSupportAction, sanitizeRequestId } from "@/lib/forbidden";

type ForbiddenStateProps = {
  title?: string;
  description?: string;
  requestId?: string | null;
  backHref?: string;
  backLabel?: string;
  compact?: boolean;
};

export function ForbiddenState({
  title,
  description,
  requestId,
  backHref = "/chat",
  backLabel,
  compact = false,
}: ForbiddenStateProps) {
  const t = useTranslations("states");
  const supportAction = getSupportAction();
  // Inside a page (compact) the page already has its <h1>.
  const Heading = compact ? "h2" : "h1";
  const safeRequestId = sanitizeRequestId(requestId ?? null);

  return (
    <section
      className={`border-app-border bg-app-surface rounded-lg border ${
        compact ? "p-4" : "p-8"
      }`}
      aria-label={t("forbidden.aria")}
    >
      <Heading
        className={`${compact ? "text-base" : "text-[22px] leading-8"} text-app-ink mb-1 font-semibold`}
      >
        {title ?? t("forbidden.title")}
      </Heading>
      <p className="text-app-ink-muted mb-5 text-sm">
        {description ?? t("forbidden.description")}
      </p>

      {safeRequestId ? (
        <p className="bg-app-subtle text-app-ink-muted mb-5 rounded-lg px-3 py-2 text-sm">
          {t("traceId")} <span className="font-semibold">{safeRequestId}</span>
        </p>
      ) : null}

      <div className="flex flex-wrap gap-3">
        <Link href={backHref} className={buttonClass("primary")}>
          {backLabel ?? t("forbidden.backLabel")}
        </Link>

        {supportAction ? (
          <Link href={supportAction.href} className={buttonClass("secondary")}>
            {supportAction.label}
          </Link>
        ) : null}
      </div>
    </section>
  );
}
