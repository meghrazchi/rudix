"use client";

import { useTranslations } from "next-intl";

import { When } from "@/components/admin/kit/When";
import { useCountsText } from "@/components/automations/results/use-counts-text";
import { useAutomationResults } from "@/components/automations/shared/use-automations";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";

/** Results of one automation, newest first. */
export function AutomationHistory({
  automationId,
  onOpenResult,
}: {
  automationId: string;
  onOpenResult: (resultId: string) => void;
}) {
  const t = useTranslations("automations.detail");
  const countsText = useCountsText();
  const results = useAutomationResults({ automationId });
  return (
    <section aria-label={t("history")}>
      <h3 className="text-app-ink mb-2 font-semibold">{t("history")}</h3>
      <SectionState
        isLoading={results.isLoading}
        error={results.error}
        onRetry={() => void results.refetch()}
      >
        {results.rows.length === 0 ? (
          <p className="text-app-ink-muted">{t("historyEmpty")}</p>
        ) : (
          <ul className="divide-app-border border-app-border divide-y border-y">
            {results.rows.map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  onClick={() => onOpenResult(row.id)}
                  className="app-focus hover:bg-app-subtle flex w-full flex-wrap items-center justify-between gap-x-4 py-2.5 text-start"
                >
                  <span className={row.read ? undefined : "font-semibold"}>
                    {countsText(row)}
                  </span>
                  <span className="text-app-ink-subtle">
                    <When value={row.created_at} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {results.hasNextPage ? (
          <Button
            size="sm"
            className="mt-3"
            loading={results.isFetchingNextPage}
            onClick={() => void results.fetchNextPage()}
          >
            {t("more")}
          </Button>
        ) : null}
      </SectionState>
    </section>
  );
}
