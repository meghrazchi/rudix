"use client";

import { useTranslations } from "next-intl";

import type { ImportFollowUp } from "@/lib/schemas/org-portability";

const FIXED = [
  "rotateKeys",
  "reconnectConnectors",
  "reenterModelKeys",
  "reverifyDomains",
  "reenableSso",
] as const;

const COVERED_CODES = new Set([
  "rotate_api_keys",
  "reconnect_connectors",
  "reenter_model_keys",
  "reverify_domains",
  "reenable_sso",
]);

/** What the owner must still do by hand after an import; secrets never travel. */
export function ImportChecklist({
  followUps,
}: {
  followUps: ImportFollowUp[];
}) {
  const t = useTranslations("adminPortability.full.import.checklist");
  return (
    <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-3">
      <h4 className="text-sm font-semibold text-indigo-900">{t("title")}</h4>
      <ul className="mt-2 list-disc space-y-1 ps-5 text-sm text-indigo-900">
        {FIXED.map((item) => (
          <li key={item}>{t(item)}</li>
        ))}
        {followUps
          .filter((item) => !COVERED_CODES.has(item.code))
          .map((item) => (
            <li key={item.code}>
              {item.message}
              {item.count !== null ? ` (${item.count})` : ""}
            </li>
          ))}
      </ul>
    </div>
  );
}
