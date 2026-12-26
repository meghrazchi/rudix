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
    <div>
      <h3 className="text-app-ink text-sm font-medium">{t("title")}</h3>
      <ul className="text-app-ink-muted mt-2 list-disc space-y-1 ps-5 text-sm">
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
