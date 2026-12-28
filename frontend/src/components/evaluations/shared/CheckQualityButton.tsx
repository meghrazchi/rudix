"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { Button, type ButtonVariant } from "@/components/ui/Button";

const CheckQualityDialog = dynamic(
  () =>
    import("@/components/evaluations/check/CheckQualityDialog").then(
      (module) => module.CheckQualityDialog,
    ),
  { ssr: false },
);

/** The main action of the evaluation pages; nothing for people who only read. */
export function CheckQualityButton({
  setId,
  variant = "primary",
}: {
  setId?: string;
  variant?: ButtonVariant;
}) {
  const t = useTranslations("evaluations.check");
  const { canManage } = useEvaluationAccess();
  const [open, setOpen] = useState(false);
  if (!canManage) return null;
  return (
    <>
      <Button variant={variant} onClick={() => setOpen(true)}>
        {t("title")}
      </Button>
      {open ? (
        <CheckQualityDialog setId={setId} onClose={() => setOpen(false)} />
      ) : null}
    </>
  );
}
