"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import type { FeatureFlagDetail } from "@/lib/api/feature-flags";

/** Asks before a feature changes for everyone, with room for the reason. */
export function FeatureDialog({
  flag,
  label,
  about,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  flag: FeatureFlagDetail;
  label: string;
  about: string | undefined;
  pending: boolean;
  error: string | null;
  onConfirm: (reason: string | null) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminFeatureFlags.dialog");
  const tUi = useTranslations("ui");
  const [reason, setReason] = useState(flag.override_reason ?? "");
  const turnOn = !flag.enabled;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t(turnOn ? "onTitle" : "offTitle", { label })}
      description={about}
      footer={
        <>
          <Button data-overlay-autofocus="true" onClick={onClose}>
            {tUi("cancel")}
          </Button>
          <Button
            variant="primary"
            loading={pending}
            onClick={() => onConfirm(reason.trim() || null)}
          >
            {t(turnOn ? "turnOn" : "turnOff")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("reason")} hint={t("scope")}>
          <Textarea
            rows={2}
            maxLength={500}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
        {error ? (
          <p role="alert" className="text-app-danger">
            {error}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
