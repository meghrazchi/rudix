"use client";

import { useLocale, useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import type { SupportedLocale } from "@/i18n/routing";
import type { SyncRun } from "@/lib/api/connector-sync";
import { formatTime } from "@/lib/i18n-format";

const NEXT_STEP: Record<string, string> = {
  auth_error: "signIn",
  connection_not_active: "signIn",
  permission_denied: "access",
  setup_incomplete: "choose",
  paging_loop: "again",
  listing_incomplete: "again",
  too_many_bad_items: "again",
  worker_lost: "again",
};

/** What the sync does now, why it waits, or why it stopped and what to do. */
export function RunProgress({ run }: { run: SyncRun }) {
  const t = useTranslations("connectors.detail.progress");
  const locale = useLocale() as SupportedLocale;
  const progress = run.progress;
  if (!progress) {
    return run.error_message ? <p>{run.error_message}</p> : null;
  }
  const { state } = progress;
  const code = progress.reason_code ?? "";
  const reason = t.has(`reasons.${code}`)
    ? t(`reasons.${code}`)
    : run.error_message;
  const isFailed = state === "failed";
  const skipped = progress.items_skipped ?? 0;
  const held = progress.deletions_held ?? 0;
  return (
    <div className="space-y-0.5 break-words">
      {!isFailed && t.has(state) ? (
        <p>
          {t(state, {
            count: progress.items_seen,
            time: progress.resume_at
              ? formatTime(progress.resume_at, locale)
              : "",
            attempt: progress.attempt ?? 0,
            max: progress.max_attempts ?? 0,
          })}
        </p>
      ) : null}
      {(isFailed || state === "retrying") && reason ? <p>{reason}</p> : null}
      {isFailed ? <p>{t(`next.${NEXT_STEP[code] ?? "later"}`)}</p> : null}
      {state === "syncing" && progress.last_progress_at ? (
        <p>
          {t.rich("lastProgress", {
            when: () => <RelativeDate value={progress.last_progress_at!} />,
          })}
        </p>
      ) : null}
      {skipped > 0 ? <p>{t("skipped", { count: skipped })}</p> : null}
      {held > 0 ? <p>{t("held", { count: held })}</p> : null}
    </div>
  );
}
