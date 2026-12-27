"use client";

import { useId, useState, type FormEvent } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { allConnectionsQuery } from "@/components/automations/card/places";
import type { CardStart } from "@/components/automations/card/card-schema";
import {
  browserZone,
  recipeOf,
  RECIPES,
  type RecipeKey,
} from "@/components/automations/shared/recipes";
import { useAutomationGallery } from "@/components/automations/shared/use-automations";
import { useErrorText } from "@/components/automations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  draftAutomation,
  type AutomationGalleryItem,
} from "@/lib/api/automations";

export type StartPanelProps = {
  /** Opens the card with what was understood. */
  onStart: (start: CardStart) => void;
};

/** A ready-made automation in one line, with what it costs. */
function RecipeButton({
  item,
  recipe,
  disabled,
  onStart,
}: {
  item: AutomationGalleryItem;
  recipe: RecipeKey;
  /** Reason why it cannot be used yet. */
  disabled: string | null;
  onStart: StartPanelProps["onStart"];
}) {
  const t = useTranslations("automations");
  const name = t(`recipes.${recipe}.name`);
  return (
    <button
      type="button"
      disabled={disabled !== null}
      onClick={() =>
        onStart({
          recipe,
          name,
          settings: item.default_settings,
          schedule: { ...item.default_schedule, timezone: browserZone() },
          notes: [],
        })
      }
      className="app-focus border-app-border bg-app-surface enabled:hover:border-app-border-control flex h-full w-full flex-col rounded-lg border p-4 text-start transition-colors disabled:cursor-not-allowed"
    >
      <span className="text-app-ink text-sm font-medium">{name}</span>
      <span className="text-app-ink-muted mt-1 text-sm">
        {disabled ?? t(`recipes.${recipe}.about`)}
      </span>
    </button>
  );
}

/** Two ways to start: one sentence, or a ready-made automation. */
export function StartPanel({ onStart }: StartPanelProps) {
  const t = useTranslations("automations.start");
  const errorText = useErrorText();
  const formId = useId();
  const [text, setText] = useState("");
  const [missing, setMissing] = useState(false);
  const gallery = useAutomationGallery();
  // Only admins are offered the check of sources, and only they may ask this.
  const sources = useQuery({
    ...allConnectionsQuery,
    enabled:
      gallery.data?.items.some(
        (entry) => entry.recipe_key === "source_problems",
      ) === true,
  });
  const draft = useMutation({
    mutationFn: (repeat: boolean) =>
      draftAutomation(text.trim(), browserZone(), repeat),
    onSuccess: ({ draft: found, notes }) => {
      const recipe = found && recipeOf(found.recipe_key);
      if (recipe) onStart({ ...found, recipe, notes });
    },
  });
  // Also for a kind these pages do not know: the question itself always works.
  const unmatched =
    draft.data !== undefined &&
    !(draft.data.draft && recipeOf(draft.data.draft.recipe_key));

  function submit(event: FormEvent) {
    event.preventDefault();
    setMissing(!text.trim());
    if (text.trim()) draft.mutate(false);
  }

  return (
    <div className="max-w-3xl space-y-8">
      <form id={formId} noValidate onSubmit={submit} className="space-y-3">
        <Field label={t("label")} error={missing ? t("required") : null}>
          <Input
            data-overlay-autofocus="true"
            value={text}
            maxLength={2000}
            placeholder={t("placeholder")}
            onChange={(event) => {
              setText(event.target.value);
              setMissing(false);
              draft.reset();
            }}
          />
        </Field>
        {draft.error ? (
          <Notice tone="danger">{errorText(draft.error)}</Notice>
        ) : null}
        {unmatched ? (
          <Notice tone="info">
            <p>{t("noMatch")}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button size="sm" onClick={() => draft.mutate(true)}>
                {t("repeat")}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                href={`/chat?question=${encodeURIComponent(text.trim())}`}
              >
                {t("ask")}
              </Button>
            </div>
          </Notice>
        ) : (
          <Button type="submit" variant="primary" loading={draft.isPending}>
            {t("submit")}
          </Button>
        )}
      </form>
      <section aria-label={t("ready")}>
        <h2 className="text-app-ink mb-3 text-sm font-semibold">
          {t("ready")}
        </h2>
        <SectionState
          isLoading={gallery.isLoading}
          error={gallery.error}
          onRetry={() => void gallery.refetch()}
        >
          <ul className="grid gap-3 sm:grid-cols-2">
            {RECIPES.map((recipe) => {
              const item = gallery.data?.items.find(
                (entry) => entry.recipe_key === recipe,
              );
              return item ? (
                <li key={recipe}>
                  <RecipeButton
                    item={item}
                    recipe={recipe}
                    disabled={
                      recipe === "source_problems" &&
                      sources.data?.items.length === 0
                        ? t("noSource")
                        : null
                    }
                    onStart={onStart}
                  />
                </li>
              ) : null;
            })}
          </ul>
        </SectionState>
      </section>
    </div>
  );
}
