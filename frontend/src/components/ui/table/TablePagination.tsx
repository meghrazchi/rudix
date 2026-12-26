"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { IconButton } from "@/components/ui/IconButton";
import type { TablePaging } from "@/components/ui/table/types";

export function TablePagination({ paging }: { paging: TablePaging }) {
  const t = useTranslations("ui");
  if (paging.kind === "more") {
    return (
      <LoadMoreFooter
        shown={paging.shown}
        total={paging.total ?? null}
        hasMore={paging.hasMore}
        isLoadingMore={paging.isLoadingMore}
        onLoadMore={paging.onLoadMore}
      />
    );
  }
  const { page, pageSize, total, onPageChange } = paging;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <nav
      aria-label={t("table.pagination")}
      className="text-app-ink-muted mt-3 flex items-center justify-between gap-3 text-sm"
    >
      <p aria-live="polite">{t("table.range", { from, to, total })}</p>
      <div className="flex items-center gap-1">
        <IconButton
          label={t("table.previousPage")}
          icon={
            <ChevronLeft aria-hidden="true" className="rtl-mirror h-4 w-4" />
          }
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        />
        <span>{t("table.pageOf", { page, pageCount })}</span>
        <IconButton
          label={t("table.nextPage")}
          icon={
            <ChevronRight aria-hidden="true" className="rtl-mirror h-4 w-4" />
          }
          disabled={page >= pageCount}
          onClick={() => onPageChange(page + 1)}
        />
      </div>
    </nav>
  );
}
