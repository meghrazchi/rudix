"use client";

import { useTranslations } from "next-intl";

import { buttonClass } from "@/components/ui/Button";

type LoadMoreFooterProps = {
  shown: number;
  total: number | null;
  hasMore: boolean;
  isLoadingMore: boolean;
  onLoadMore: () => void;
  /** Adds "Search to find more" while more rows exist (for pickers). */
  searchHint?: boolean;
  className?: string;
};

/** Row count, a "Load more" button, and a polite live region for loading. */
export function LoadMoreFooter({
  shown,
  total,
  hasMore,
  isLoadingMore,
  onLoadMore,
  searchHint = false,
  className,
}: LoadMoreFooterProps) {
  const t = useTranslations("common.pagination");
  const knownTotal = total ?? (hasMore ? null : shown);

  return (
    <div
      className={
        className ??
        "text-app-ink-muted flex flex-wrap items-center justify-between gap-3 px-1 py-2 text-sm"
      }
    >
      <p aria-live="polite" data-testid="load-more-count">
        {knownTotal === null
          ? null
          : t("showingCount", { shown, total: knownTotal })}
        {searchHint && hasMore ? (
          <span className="ms-1">· {t("searchToFind")}</span>
        ) : null}
      </p>
      <span role="status" aria-live="polite" className="sr-only">
        {isLoadingMore ? t("loadingMore") : ""}
      </span>
      {hasMore ? (
        <button
          type="button"
          onClick={onLoadMore}
          disabled={isLoadingMore}
          aria-busy={isLoadingMore}
          className={buttonClass("secondary", "sm")}
        >
          {isLoadingMore ? t("loadingMore") : t("loadMore")}
        </button>
      ) : null}
    </div>
  );
}
