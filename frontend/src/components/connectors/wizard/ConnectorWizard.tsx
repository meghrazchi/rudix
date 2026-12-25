"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";

import type { ConnectorWizardConfig } from "./types";

/** Steps in a row, the fields of one step, and back, cancel, next. */
export function ConnectorWizard<TState extends Record<string, unknown>>({
  config,
}: {
  config: ConnectorWizardConfig<TState>;
}) {
  const t = useTranslations("connectors.setup.wizard");
  const { steps, initialState, onComplete, onCancel } = config;
  const [current, setCurrent] = useState(0);
  const [state, setState] = useState<TState>(initialState);
  const [completing, setCompleting] = useState(false);

  const step = steps[current];
  const StepComponent = step.component;
  const canProceed = step.canProceed ? step.canProceed(state) : true;
  const isLast = current === steps.length - 1;

  function goNext() {
    if (!isLast) setCurrent((index) => index + 1);
  }

  async function handleComplete() {
    setCompleting(true);
    try {
      await onComplete(state);
    } finally {
      setCompleting(false);
    }
  }

  return (
    <div>
      <ol className="mb-6 flex flex-wrap gap-x-6 gap-y-2 text-sm">
        {steps.map(({ key, label }, index) => (
          <li
            key={key}
            aria-current={index === current ? "step" : undefined}
            className={clsx(
              "inline-flex items-center gap-1.5",
              index === current
                ? "text-app-accent font-medium"
                : index < current
                  ? "text-app-ink"
                  : "text-app-ink-subtle",
            )}
          >
            {index < current ? (
              <Check aria-hidden="true" className="h-4 w-4" />
            ) : (
              <span>{index + 1}.</span>
            )}
            <span>{label}</span>
          </li>
        ))}
      </ol>
      <StepComponent
        state={state}
        onChange={(patch) =>
          setState((previous) => ({ ...previous, ...patch }))
        }
        onNext={goNext}
      />
      <div className="border-app-border mt-8 flex flex-wrap items-center justify-end gap-2 border-t pt-4">
        {onCancel ? (
          <Button variant="ghost" className="me-auto" onClick={onCancel}>
            {t("cancel")}
          </Button>
        ) : null}
        <Button
          disabled={current === 0}
          onClick={() => setCurrent((index) => index - 1)}
        >
          {t("back")}
        </Button>
        {isLast ? (
          <Button
            variant="primary"
            loading={completing}
            disabled={!canProceed}
            onClick={() => void handleComplete()}
          >
            {completing ? t("connecting") : t("complete")}
          </Button>
        ) : (
          <Button variant="primary" disabled={!canProceed} onClick={goNext}>
            {t("next")}
          </Button>
        )}
      </div>
    </div>
  );
}
