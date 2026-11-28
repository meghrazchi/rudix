"use client";

import { useCallback, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  SecondFactorInput,
  isSecondFactorComplete,
  toSecondFactor,
  type SecondFactorMode,
} from "@/components/auth/SecondFactorInput";
import { isApiClientError } from "@/lib/api/errors";
import { requestStepUp } from "@/lib/api/mfa";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

/** Asks for a TOTP or recovery code and returns a step-up token (R09-02). */
export default function StepUpDialog({
  onDone,
}: {
  onDone: (token: string | null) => void;
}) {
  const t = useTranslations("authMfa.stepUp");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [mode, setMode] = useState<SecondFactorMode>("totp");
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Stable so the focus trap does not re-run (and move focus) on each render.
  const close = useCallback(() => onDone(null), [onDone]);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="step-up-title"
        className="w-full max-w-sm rounded-2xl border border-[#c7c4d8] bg-white p-6 text-[#1b1b24] shadow-xl"
      >
        <h2 id="step-up-title" className="text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="mt-1 mb-4 text-sm text-[#464555]">{t("description")}</p>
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
            <p role="alert" className="text-sm text-rose-700">
              {error}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => onDone(null)}
              className="rounded-xl border border-[#c7c4d8] px-4 py-2 text-sm font-semibold"
            >
              {t("cancel")}
            </button>
            <button
              type="submit"
              disabled={pending}
              className="rounded-xl bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
            >
              {pending ? t("confirming") : t("confirm")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
