"use client";

import { useTranslations } from "next-intl";

import { sortParts } from "@/components/automations/results/part-content";
import { ResultRows } from "@/components/automations/results/ResultRows";
import { ResultText } from "@/components/automations/results/ResultText";
import type { AutomationResult } from "@/lib/api/automations";

const FIGURES = ["more", "removed", "without_date", "not_looked_at"] as const;

/** The content of a result, in the drawer and in a preview. */
export function ResultBody({ result }: { result: AutomationResult }) {
  const t = useTranslations("automations");
  const { texts, groups, figures, hidden } = sortParts(result.parts);
  const hasContent = result.parts.some((part) => part.type !== "hidden");
  if (!hasContent) {
    return <p>{t(hidden ? "result.allHidden" : "result.nothing")}</p>;
  }
  return (
    <div className="space-y-5">
      {texts.map((content, index) => (
        <ResultText key={index} content={content} />
      ))}
      {groups.map(([group, rows]) => (
        <ResultRows key={group} group={group} rows={rows} />
      ))}
      {figures.map(({ name, value }) => {
        const known = FIGURES.find((key) => key === name);
        return known ? (
          <p key={name} className="text-app-ink-muted">
            {t(`parts.figure.${known}`, { value })}
          </p>
        ) : null;
      })}
      {hidden ? (
        <p className="text-app-ink-muted">{t("parts.hidden")}</p>
      ) : null}
    </div>
  );
}
