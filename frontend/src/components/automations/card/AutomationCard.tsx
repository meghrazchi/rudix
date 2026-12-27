"use client";

import { useId, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { FormProvider, useForm, useWatch } from "react-hook-form";

import { Notice } from "@/components/admin/kit/Notice";
import { Disclosure } from "@/components/admin/kit/Section";
import { CardDone } from "@/components/automations/card/CardDone";
import {
  ADVANCED,
  cardSchema,
  previewKey,
  readStart,
  toOptions,
  toSchedule,
  toSettings,
  type CardForm,
  type CardStart,
} from "@/components/automations/card/card-schema";
import { MoreOptions } from "@/components/automations/card/MoreOptions";
import { PlacePicker } from "@/components/automations/card/PlacePicker";
import { PreviewPanel } from "@/components/automations/card/PreviewPanel";
import { usePreview } from "@/components/automations/card/use-preview";
import { WhatFields } from "@/components/automations/card/WhatFields";
import { WhenFields } from "@/components/automations/card/WhenFields";
import { useAutomationGallery } from "@/components/automations/shared/use-automations";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { createAutomation, updateAutomation } from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

const NOTES = [
  "place_not_found",
  "time_not_understood",
  "not_understood",
] as const;

/**
 * One automation on one card: what, when, where. A new one shows a real result
 * before it is turned on; everything else has a default behind "More options".
 */
export function AutomationCard({
  start,
  onClose,
}: {
  start: CardStart;
  onClose: () => void;
}) {
  const t = useTranslations("automations");
  const ui = useTranslations("ui");
  const { automation, recipe } = start;
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const gallery = useAutomationGallery();
  const preview = usePreview();
  const [advanced, setAdvanced] = useState(false);
  // One per card: a repeated click or a lost answer makes one automation.
  const [idempotencyKey] = useState(() => crypto.randomUUID());
  const [initial] = useState(() => readStart(start));
  const form = useForm<CardForm>({
    resolver: zodResolver(cardSchema),
    defaultValues: initial,
  });
  const values = useWatch({ control: form.control }) as CardForm;
  const key = previewKey(values);
  const isBased =
    start.based === true && key === previewKey(initial) && preview.key === null;
  const hasPreview = preview.key === key;

  const save = useMutation({
    mutationFn: (saved: CardForm) => {
      const payload = {
        name: saved.name,
        settings: toSettings(saved),
        schedule: toSchedule(saved),
        options: toOptions(saved, automation),
      };
      return automation
        ? updateAutomation(automation.id, {
            ...payload,
            revision: automation.revision,
          })
        : createAutomation(
            {
              ...payload,
              recipe_key: recipe,
              preview_run_id:
                hasPreview && preview.isReady ? preview.runId : null,
            },
            idempotencyKey,
          );
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: queryKeys.automations.all });
      if (automation) onClose();
    },
  });
  const submit = (action: (saved: CardForm) => void) =>
    form.handleSubmit(action, (errors) => {
      if (ADVANCED.some((name) => errors[name])) setAdvanced(true);
    });
  const turnOn = submit((saved) => save.mutate(saved));

  if (save.data && !automation) {
    return <CardDone automation={save.data} onClose={onClose} />;
  }

  const looksElsewhere =
    JSON.stringify(toSettings(values)) !== JSON.stringify(toSettings(initial));
  const item = gallery.data?.items.find((entry) => entry.recipe_key === recipe);
  const isReady = isBased || (hasPreview && preview.isReady);
  const notes = NOTES.filter((note) => start.notes.includes(note));
  return (
    <Drawer
      open
      size="lg"
      onClose={onClose}
      title={automation ? t("card.editTitle") : t(`recipes.${recipe}.name`)}
      description={automation ? automation.name : t(`recipes.${recipe}.about`)}
      footer={
        automation || isReady ? (
          <>
            <Button onClick={onClose}>{ui("cancel")}</Button>
            <Button
              type="submit"
              form={formId}
              variant="primary"
              loading={save.isPending}
              disabled={!gallery.data}
            >
              {t(automation ? "card.save" : "card.turnOn")}
            </Button>
          </>
        ) : (
          <>
            <Button
              loading={save.isPending}
              disabled={!gallery.data}
              onClick={() => void turnOn()}
            >
              {t("card.skip")}
            </Button>
            <Button
              type="submit"
              form={formId}
              variant="primary"
              loading={hasPreview && preview.isBusy}
              disabled={!gallery.data}
            >
              {t("card.preview")}
            </Button>
          </>
        )
      }
    >
      <SectionState
        isLoading={gallery.isLoading}
        error={gallery.error}
        onRetry={() => void gallery.refetch()}
      >
        <FormProvider {...form}>
          <form
            id={formId}
            noValidate
            className="space-y-5"
            onSubmit={automation || isReady ? turnOn : submit(preview.show)}
          >
            {notes.map((note) => (
              <Notice key={note} tone="warning">
                {t(`card.notes.${note}`)}
              </Notice>
            ))}
            <WhatFields />
            <WhenFields kinds={item?.schedules ?? [initial.kind]} />
            <PlacePicker />
            {automation && looksElsewhere ? (
              <Notice tone="info">{t("card.forgets")}</Notice>
            ) : null}
            {item ? (
              <p className="text-app-ink-muted">{t(`cost.${item.cost}`)}</p>
            ) : null}
            <Disclosure label={t("card.advanced")} defaultOpen={advanced}>
              <MoreOptions costs={item?.cost !== "none"} />
            </Disclosure>
            {isBased ? <Notice tone="info">{t("card.based")}</Notice> : null}
            {hasPreview ? <PreviewPanel preview={preview} /> : null}
            {save.error ? (
              <Notice tone="danger">{errorText(save.error)}</Notice>
            ) : null}
          </form>
        </FormProvider>
      </SectionState>
    </Drawer>
  );
}
