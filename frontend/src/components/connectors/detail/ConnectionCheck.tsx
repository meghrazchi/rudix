"use client";

import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import {
  checkConnection,
  type ConnectionCheckStep,
} from "@/lib/api/connector-setup";
import { getApiErrorMessage } from "@/lib/api/errors";

function StepResult({ step }: { step: ConnectionCheckStep }) {
  const t = useTranslations("connectors.detail");
  const note = t.has(`check.notes.${step.code}`)
    ? t(`check.notes.${step.code}`)
    : t.has(`progress.reasons.${step.code}`)
      ? t(`progress.reasons.${step.code}`)
      : step.status === "failed"
        ? step.message
        : null;
  return (
    <li>
      <div className="flex flex-wrap gap-x-3">
        <span className="text-app-ink">{t(`check.steps.${step.name}`)}</span>
        <StatusText
          label={t(`check.status.${step.status}`)}
          tone={step.status === "failed" ? "danger" : "neutral"}
        />
      </div>
      {note ? <p className="text-app-ink-muted">{note}</p> : null}
    </li>
  );
}

/** Tries the stored access: sign in, list one page, read one item. */
export function ConnectionCheck({ connectionId }: { connectionId: string }) {
  const t = useTranslations("connectors.detail.check");
  const check = useMutation({
    mutationFn: () => checkConnection(connectionId),
  });
  return (
    <section aria-labelledby="connection-check-title" className="text-sm">
      <h2
        id="connection-check-title"
        className="text-app-ink mb-1 text-base font-semibold"
      >
        {t("title")}
      </h2>
      <p className="text-app-ink-muted mb-3">{t("description")}</p>
      <Button loading={check.isPending} onClick={() => check.mutate()}>
        {check.isPending ? t("checking") : t("action")}
      </Button>
      {check.error ? (
        <p role="alert" className="text-app-danger mt-3">
          {getApiErrorMessage(check.error)}
        </p>
      ) : null}
      {check.data ? (
        <div role="status" className="mt-3 space-y-3">
          <p className="text-app-ink font-medium">
            {check.data.ok ? t("allGood") : t("problem")}
          </p>
          <ul className="space-y-2">
            {check.data.steps.map((step) => (
              <StepResult key={step.name} step={step} />
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
