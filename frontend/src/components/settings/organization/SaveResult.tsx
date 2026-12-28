"use client";

import { useTranslations } from "next-intl";

/**
 * Names of the values the server did not take over: some installations accept
 * only a part of these forms and answer with their own values.
 */
export function notKept<Payload extends object>(
  sent: Payload,
  returned: object,
  labels: Record<keyof Payload, string>,
): string[] {
  const answer = returned as Partial<Record<keyof Payload, unknown>>;
  return (Object.keys(sent) as (keyof Payload)[])
    .filter((key) => JSON.stringify(sent[key]) !== JSON.stringify(answer[key]))
    .map((key) => labels[key]);
}

export function SaveResult({ lost }: { lost: readonly string[] }) {
  const t = useTranslations("settings.organization");
  if (lost.length === 0) return <span role="status">{t("saved")}</span>;
  return (
    <span role="alert" className="text-app-warning">
      {t("notKept", { fields: lost.join(", ") })}
    </span>
  );
}
