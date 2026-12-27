"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  SecondFactorInput,
  isSecondFactorComplete,
  toSecondFactor,
  type SecondFactorMode,
} from "@/components/auth/SecondFactorInput";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import { isApiClientError } from "@/lib/api/errors";
import { requestStepUp } from "@/lib/api/mfa";

/** Asks for a TOTP or recovery code and returns a step-up token (R09-02). */
export default function StepUpDialog({
  onDone,
}: {
  onDone: (token: string | null) => void;
}) {
  const t = useTranslations("authMfa.stepUp");
  const [mode, setMode] = useState<SecondFactorMode>("totp");
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(): Promise<void> {
    if (!isSecondFactorComplete(mode, value)) {
      setError(t("invalidCode"));
      return;
    }
    setPending(true);
    setError(null);
    try {
      const result = await requestStepUp(toSecondFactor(mode, value));
      onDone(result.step_up_token);
    } catch (caught) {
      const requiresMfa =
        isApiClientError(caught) && caught.code === "step_up_requires_mfa";
      setError(requiresMfa ? t("requiresMfa") : t("invalidCode"));
      setValue("");
      setPending(false);
    }
  }

  return (
    <Dialog
      open
      onClose={() => onDone(null)}
      title={t("title")}
      description={t("description")}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
        className="space-y-4"
      >
        <SecondFactorInput
          id="step-up-code"
          namespace="stepUp"
          mode={mode}
          value={value}
          onChange={setValue}
          onModeChange={setMode}
        />
        {error ? (
          <p role="alert" className="text-app-danger">
            {error}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button onClick={() => onDone(null)}>{t("cancel")}</Button>
          <Button type="submit" variant="primary" disabled={pending}>
            {pending ? t("confirming") : t("confirm")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
