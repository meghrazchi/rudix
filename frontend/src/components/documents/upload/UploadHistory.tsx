"use client";

import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/Badge";
import type { UploadBatchRecord } from "@/components/documents/upload/types";

/** What was uploaded since the page was opened, closed at first. */
export function UploadHistory({ batches }: { batches: UploadBatchRecord[] }) {
  const t = useTranslations("documents.uploadModal");
  return (
    <details>
      <summary className="app-focus cursor-pointer rounded font-medium">
        {t("historyTitle")}
      </summary>
      <ul className="divide-app-border mt-2 divide-y">
        {batches.map((batch) => (
          <li key={batch.id} className="py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-app-ink-muted me-auto">
                {t("historyBatch", {
                  time: new Date(batch.startedAt).toLocaleTimeString(),
                  count: batch.total,
                })}
              </span>
              {batch.succeeded > 0 ? (
                <Badge tone="success">
                  {batch.succeeded} {t("historyOk")}
                </Badge>
              ) : null}
              {batch.failed > 0 ? (
                <Badge tone="danger">
                  {batch.failed} {t("historyFailed")}
                </Badge>
              ) : null}
              {batch.canceled > 0 ? (
                <Badge>
                  {batch.canceled} {t("historyCanceled")}
                </Badge>
              ) : null}
            </div>
            <p dir="auto" className="text-app-ink-subtle mt-0.5 truncate">
              {batch.files.join(", ")}
            </p>
          </li>
        ))}
      </ul>
    </details>
  );
}
