"use client";

import { useTranslations } from "next-intl";

import { Disclosure } from "@/components/admin/kit/Section";

const ITEMS = ["secrets", "billing", "caches", "others"] as const;

/** What an organization archive never carries (plan section 7). */
export function NotTransferredList() {
  const t = useTranslations("adminPortability.full.notTransferred");
  return (
    <div className="border-app-border border-b">
      <Disclosure label={t("title")}>
        <ul className="text-app-ink-muted list-disc space-y-1 ps-5 text-sm">
          {ITEMS.map((item) => (
            <li key={item}>{t(item)}</li>
          ))}
        </ul>
      </Disclosure>
    </div>
  );
}
