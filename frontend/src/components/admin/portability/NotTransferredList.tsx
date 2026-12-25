"use client";

import { useTranslations } from "next-intl";

const ITEMS = ["secrets", "billing", "caches", "others"] as const;

/** What an organization archive never carries (plan section 7); shown before export. */
export function NotTransferredList() {
  const t = useTranslations("adminPortability.full.notTransferred");
  return (
    <div className="border-app-warning bg-app-warning-soft rounded-lg border px-4 py-3">
      <h3 className="text-app-warning text-sm font-semibold">{t("title")}</h3>
      <ul className="text-app-warning mt-2 list-disc space-y-1 ps-5 text-sm">
        {ITEMS.map((item) => (
          <li key={item}>{t(item)}</li>
        ))}
      </ul>
    </div>
  );
}
