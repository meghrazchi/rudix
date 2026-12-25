"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";

type GraphPagerProps = {
  label: string;
  page: number;
  hasNext: boolean;
  onPage: (page: number) => void;
};

/** What the page shows, with a step back and forward. */
export function GraphPager({ label, page, hasNext, onPage }: GraphPagerProps) {
  const t = useTranslations("graphExplorer");
  return (
    <div className="border-app-border text-app-ink-muted flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3 text-sm">
      <p>{label}</p>
      {page > 0 || hasNext ? (
        <div className="flex gap-2">
          <Button
            size="sm"
            disabled={page === 0}
            onClick={() => onPage(page - 1)}
          >
            {t("previous")}
          </Button>
          <Button
            size="sm"
            disabled={!hasNext}
            onClick={() => onPage(page + 1)}
          >
            {t("next")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
