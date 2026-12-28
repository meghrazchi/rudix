"use client";

import { ChevronRight, CircleAlert, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { useAttention } from "@/components/admin/overview/use-attention";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import type { NavItemKey } from "@/lib/navigation/definition";

const ICON = {
  danger: { Icon: CircleAlert, className: "text-app-danger" },
  warning: { Icon: TriangleAlert, className: "text-app-warning" },
} as const;

/** Things to act on, each a link to the page where it is solved. */
export function AttentionList({
  canOpen,
}: {
  canOpen: (page: NavItemKey) => boolean;
}) {
  const t = useTranslations("adminOverview.attention");
  const { hasChecks, isLoading, items, failedCount, retry } =
    useAttention(canOpen);
  if (!hasChecks) return null;

  return (
    <section aria-labelledby="overview-attention">
      <h2
        id="overview-attention"
        className="text-app-ink mb-2 text-base font-semibold"
      >
        {t("title")}
      </h2>
      {items.length > 0 ? (
        <ul className="border-app-border divide-app-border divide-y rounded-lg border">
          {items.map(({ key, count, severity, href }) => {
            const { Icon, className } = ICON[severity];
            return (
              <li key={key}>
                <Link
                  href={href}
                  className="app-focus hover:bg-app-subtle flex items-center gap-3 rounded-lg px-4 py-3 text-sm"
                >
                  <Icon
                    aria-hidden="true"
                    className={`h-4 w-4 shrink-0 ${className}`}
                  />
                  <span className="min-w-0 flex-1 sm:flex sm:gap-2">
                    <span className="text-app-ink block font-medium">
                      {t(`items.${key}.label`, { count })}
                    </span>
                    <span className="text-app-ink-muted block">
                      {t(`items.${key}.hint`)}
                    </span>
                  </span>
                  <ChevronRight
                    aria-hidden="true"
                    className="rtl-mirror text-app-ink-subtle h-4 w-4 shrink-0"
                  />
                </Link>
              </li>
            );
          })}
        </ul>
      ) : isLoading ? (
        <SkeletonBlock rows={2} />
      ) : failedCount === 0 ? (
        <p className="text-app-ink-muted text-sm">{t("none")}</p>
      ) : null}
      {failedCount > 0 ? (
        <p
          role="status"
          className="text-app-ink-muted mt-2 flex flex-wrap items-center gap-2 text-sm"
        >
          {t("incomplete", { count: failedCount })}
          <Button variant="ghost" size="sm" onClick={retry}>
            {t("retry")}
          </Button>
        </p>
      ) : null}
    </section>
  );
}
