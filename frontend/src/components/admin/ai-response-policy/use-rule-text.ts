import { useCallback } from "react";
import { useTranslations } from "next-intl";

const RULES = [
  "blocked_topic",
  "topic_not_in_allowed_list",
  "citation_required_but_missing",
  "min_sources_required",
  "confidence_below_threshold",
  "not_found_refused",
  "not_found_warning",
  "stale_sources",
  "stale_sources_warning",
];

/** Why a rule applied, in words. The server sends `code` or `code:value`. */
export function useRuleText(): (rule: string) => string {
  const t = useTranslations("adminAnswerRules.reasons");
  return useCallback(
    (rule) => {
      const [code, ...rest] = rule.split(":");
      return RULES.includes(code)
        ? t(code, { value: rest.join(":") })
        : rule.replaceAll("_", " ");
    },
    [t],
  );
}
