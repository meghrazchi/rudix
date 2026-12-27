"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import type { Preview } from "@/components/automations/card/use-preview";
import { ResultBody } from "@/components/automations/results/ResultBody";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { useOutcomeText } from "@/components/automations/shared/use-state-text";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";

/** What the first result looks like, with the person's own sources. */
export function PreviewPanel({ preview }: { preview: Preview }) {
  const t = useTranslations("automations.card");
  const errorText = useErrorText();
  const outcomeText = useOutcomeText();
  const { error, result, outcome } = preview;
  // These two say what to do; every other ending only says it did not work.
  const limited = outcome === "budget_reached" || outcome === "quota_reached";
  return (
    <section
      aria-label={t("previewTitle")}
      className="border-app-border space-y-3 border-t pt-5"
    >
      <h3 className="text-app-ink font-semibold">{t("previewTitle")}</h3>
      {preview.isBusy ? (
        <div role="status" className="space-y-3">
          <p className="text-app-ink-muted">
            {t(preview.isSlow ? "previewSlow" : "previewBusy")}
          </p>
          <SkeletonBlock rows={3} />
        </div>
      ) : error ? (
        <Notice tone="danger">{errorText(error)}</Notice>
      ) : preview.hasFailed ? (
        <Notice tone="warning">
          {limited ? outcomeText(outcome) : t("previewFailed")}
        </Notice>
      ) : result && result.kind !== "nothing_new" ? (
        <ResultBody result={result} />
      ) : (
        <p>{t("previewNothing")}</p>
      )}
    </section>
  );
}
