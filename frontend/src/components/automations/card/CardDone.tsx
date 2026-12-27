"use client";

import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { useNextText } from "@/components/automations/shared/use-schedule-text";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";
import type { Automation } from "@/lib/api/automations";

/** It is on, and when something comes. */
export function CardDone({
  automation,
  onClose,
}: {
  automation: Automation;
  onClose: () => void;
}) {
  const t = useTranslations("automations.card");
  const ui = useTranslations("ui");
  const router = useRouter();
  const nextText = useNextText();
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("doneTitle")}
      description={<bdi>{automation.name}</bdi>}
      footer={
        <>
          <Button onClick={onClose}>{ui("close")}</Button>
          <Button
            variant="primary"
            onClick={() => {
              // The page may already be the one below this dialog.
              onClose();
              router.push("/automations?tab=mine");
            }}
          >
            {t("see")}
          </Button>
        </>
      }
    >
      <p role="status">{t("doneNext", { when: nextText(automation) })}</p>
    </Dialog>
  );
}
