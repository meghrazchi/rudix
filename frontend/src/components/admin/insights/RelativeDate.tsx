"use client";

import { useLocale } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatDateTime, formatRelativeTime } from "@/lib/i18n-format";

/** "2 days ago" with the full date on hover; a dash without a date. */
export function RelativeDate({ value }: { value: string | null | undefined }) {
  const locale = useLocale() as SupportedLocale;
  if (!value) return <>-</>;
  return (
    <time dateTime={value} title={formatDateTime(value, locale)}>
      {formatRelativeTime(value, locale)}
    </time>
  );
}
