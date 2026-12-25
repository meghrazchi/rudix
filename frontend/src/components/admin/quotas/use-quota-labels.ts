"use client";

import { useLocale, useTranslations } from "next-intl";

import type { SupportedLocale } from "@/i18n/routing";
import { formatFileSize, formatNumber } from "@/lib/i18n-format";

/** Names and amounts of the limits in the language of the page. */
export function useQuotaLabels() {
  const t = useTranslations("adminQuotas");
  const locale = useLocale() as SupportedLocale;
  return {
    nameOf: (type: string) =>
      t.has(`quotaTypes.${type}`) ? t(`quotaTypes.${type}`) : type,
    amount: (type: string, value: number) =>
      type === "storage_bytes"
        ? formatFileSize(value, locale)
        : formatNumber(value, locale),
  };
}
