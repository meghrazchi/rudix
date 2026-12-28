"use client";

import { useLocale } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatDateTime, formatRelativeTime } from "@/lib/i18n-format";

/** "3 days ago", with the full date and time on hover. */
export function When({
  value,
  empty = "-",
}: {
  value: string | null | undefined;
  /** Text without a date, for example "Never". */
  empty?: string;
}) {
  const locale = useLocale() as SupportedLocale;
  if (!value || Number.isNaN(Date.parse(value))) return <span>{empty}</span>;
  return (
    <time
      dateTime={value}
      title={formatDateTime(value, locale)}
      className="whitespace-nowrap"
    >
      {formatRelativeTime(value, locale)}
    </time>
  );
}
