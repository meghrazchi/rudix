"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { useOutcomeText } from "@/components/automations/shared/use-state-text";
import type { useRunNow } from "@/components/automations/mine/use-run-now";
import { Button } from "@/components/ui/Button";

/** How a run started here is going, up to its result. */
export function RunProgress({
  run,
  onOpenResult,
}: {
  run: ReturnType<typeof useRunNow>;
  onOpenResult: (resultId: string) => void;
}) {
  const t = useTranslations("automations.detail");
  const errorText = useErrorText();
  const outcomeText = useOutcomeText();
  if (run.error) return <Notice tone="danger">{errorText(run.error)}</Notice>;
  if (run.isBusy) {
    return (
      <p role="status" className="text-app-ink-muted">
        {t("busy")}
      </p>
    );
  }
  const { ended } = run;
  if (!ended) return null;
  const resultId = ended.result_id;
  return (
    <Notice
      tone={resultId ? "success" : "info"}
      action={
        resultId ? (
          <Button size="sm" onClick={() => onOpenResult(resultId)}>
            {t("openResult")}
          </Button>
        ) : undefined
      }
    >
      {outcomeText(ended.outcome ?? "failed")}
    </Notice>
  );
}
