"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { CalendarSync } from "lucide-react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import type { CardStart } from "@/components/automations/card/card-schema";
import { useMayAutomate } from "@/components/automations/shared/access";
import { browserZone } from "@/components/automations/shared/recipes";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { IconButton } from "@/components/ui/IconButton";
import { draftAutomation } from "@/lib/api/automations";

const AutomationCard = dynamic(
  () =>
    import("@/components/automations/card/AutomationCard").then(
      (module) => module.AutomationCard,
    ),
  { ssr: false },
);

/** Turns the question of a good answer into an automation. */
export function RepeatQuestionButton({ question }: { question: string }) {
  const t = useTranslations("automations.repeat");
  const mayAutomate = useMayAutomate();
  const errorText = useErrorText();
  const [start, setStart] = useState<CardStart | null>(null);
  const draft = useMutation({
    mutationFn: () => draftAutomation(question, browserZone(), true),
    onSuccess: ({ draft: found, notes }) => {
      if (!found) return;
      setStart({ ...found, recipe: "repeat_question", notes, based: true });
    },
  });
  if (!mayAutomate) return null;
  return (
    <>
      <IconButton
        size="sm"
        label={t("action")}
        icon={<CalendarSync aria-hidden="true" className="h-4 w-4" />}
        disabled={draft.isPending}
        onClick={() => draft.mutate()}
      />
      {draft.error ? (
        <span role="alert" className="text-app-danger text-xs">
          {errorText(draft.error)}
        </span>
      ) : null}
      {start ? (
        <AutomationCard start={start} onClose={() => setStart(null)} />
      ) : null}
    </>
  );
}
