"use client";

import { useTranslations } from "next-intl";

const ITEMS = ["secrets", "billing", "caches", "others"] as const;

/** What an organization archive never carries (plan section 7); shown before export. */
export function NotTransferredList() {
  const t = useTranslations("adminPortability.full.notTransferred");
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
      <h3 className="text-sm font-semibold text-amber-900">{t("title")}</h3>
      <ul className="mt-2 list-disc space-y-1 ps-5 text-sm text-amber-900">
        {ITEMS.map((item) => (
          <li key={item}>{t(item)}</li>
        ))}
      </ul>
    </div>
  );
}
