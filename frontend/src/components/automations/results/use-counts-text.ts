"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import type { AutomationResultSummary } from "@/lib/api/automations";

/** Numbers worth telling, by kind of automation. */
const COUNTS = {
  weekly_changes: ["new", "changed", "gained", "removed"],
  topic_watch: ["matches", "maybe"],
  dates_ahead: ["dates"],
  source_problems: ["problems"],
} as const;

/** One line about a result: "2 new documents, 1 changed". */
export function useCountsText(): (
  result: Pick<AutomationResultSummary, "kind" | "counts" | "automation">,
) => string {
  const t = useTranslations("automations.counts");
  return useCallback(
    ({ kind, counts, automation }) => {
      if (kind === "nothing_new") return t("nothing");
      const recipe = automation.recipe_key;
      if (recipe === "repeat_question") {
        return t(counts.answers > 0 ? "answers" : "noAnswer");
      }
      const keys = Object.hasOwn(COUNTS, recipe)
        ? COUNTS[recipe as keyof typeof COUNTS]
        : [];
      const parts = keys.flatMap((key) =>
        counts[key] > 0 ? [t(key, { count: counts[key] })] : [],
      );
      return parts.length > 0 ? parts.join(", ") : t("some");
    },
    [t],
  );
}
