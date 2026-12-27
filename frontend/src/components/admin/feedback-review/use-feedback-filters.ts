"use client";

import {
  CATEGORIES,
  REASONS,
  REVIEW_STATUSES,
  SEVERITIES,
  type FeedbackFilters,
} from "@/components/admin/feedback-review/feedback-values";
import { useUrlFilters } from "@/components/ui/use-url-state";

const ALLOWED = {
  status: REVIEW_STATUSES,
  rating: ["up", "down"],
  severity: SEVERITIES,
  category: CATEGORIES,
  reason: REASONS,
  model_name: null,
  document_id: null,
  confidence_min: null,
  confidence_max: null,
} satisfies Partial<Record<keyof FeedbackFilters, readonly string[] | null>>;
type Key = keyof typeof ALLOWED;

/** Confidence is a share of one; anything else in an old link is dropped. */
function share(text: string | undefined): number | undefined {
  const value = Number.parseFloat(text ?? "");
  return value >= 0 && value <= 1 ? value : undefined;
}

/** Filters of the feedback list, kept in the address. */
export function useFeedbackFilters(): [
  FeedbackFilters,
  (changed: FeedbackFilters) => void,
] {
  const [values, setValues] = useUrlFilters(ALLOWED);
  const { confidence_min: min, confidence_max: max, ...words } = values;
  const filters: FeedbackFilters = { ...words } as FeedbackFilters;
  if (share(min) !== undefined) filters.confidence_min = share(min);
  if (share(max) !== undefined) filters.confidence_max = share(max);
  return [
    filters,
    (changed) =>
      setValues(
        Object.fromEntries(
          Object.entries(changed).map(([key, value]) => [
            key,
            value == null ? null : String(value),
          ]),
        ) as Partial<Record<Key, string | null>>,
      ),
  ];
}
