"use client";

import { useLocale } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatDateTime, formatRelativeTime } from "@/lib/i18n-format";

/** "2 days ago", with the full date and time on hover. */
export function RelativeDate({ value }: { value: string }) {
  const locale = useLocale() as SupportedLocale;
  if (Number.isNaN(new Date(value).getTime())) return <span>{value}</span>;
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
