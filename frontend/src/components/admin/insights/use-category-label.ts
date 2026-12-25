"use client";

import { useTranslations } from "next-intl";

/** Feedback category in words; unknown ones lose only their underscores. */
export function useCategoryLabel(): (category: string) => string {
  const t = useTranslations("chat.feedback.categoryLabels");
  return (category) =>
    t.has(category) ? t(category) : category.replace(/_/g, " ");
}
