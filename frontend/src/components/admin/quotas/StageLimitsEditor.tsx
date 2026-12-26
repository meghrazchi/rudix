"use client";

import { useState } from "react";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  OPTIONAL_STAGES,
  updateStageLimits,
  type OptionalStage,
  type StageLimits,
} from "@/lib/api/quotas";

type Draft = { allowAll: boolean; allowed: Record<OptionalStage, boolean> };

function draftFrom(limits: Record<string, boolean> | null | undefined): Draft {
  const allowed = Object.fromEntries(
    OPTIONAL_STAGES.map((stage) => [stage, limits?.[stage] !== false]),
  ) as Record<OptionalStage, boolean>;
  return { allowAll: limits == null, allowed };
}

/** Limits the draft would save: ``null`` for "allow all", else one key per stage. */
export function stageLimitsFromDraft(draft: Draft): StageLimits {
  if (draft.allowAll) {
    return null;
  }
  return { ...draft.allowed };
}

/**
 * Plan stage limits of the organisation's quota policy (0.9.0, R09-09). Owners and admins
 * edit them; an excluded stage never runs, whatever flags, RAG profiles, or AI policies say.
 */
export function StageLimitsEditor({
  stageLimits,
  canEdit,
}: {
  stageLimits: Record<string, boolean> | null | undefined;
  canEdit: boolean;
}) {
  const t = useTranslations("adminQuotas.stageLimits");
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => draftFrom(stageLimits));
  const [saved, setSaved] = useState(false);

  const mutation = useMutation({
    mutationFn: (limits: StageLimits) => updateStageLimits(limits),
    onSuccess: (policy) => {
      setDraft(draftFrom(policy.stage_limits));
      setSaved(true);
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
    },
    onError: () => setSaved(false),
  });

  const disabled = !canEdit || mutation.isPending;

  return (
    <section aria-labelledby="stage-limits-title" className="max-w-2xl">
      <h2
        id="stage-limits-title"
        className="text-app-ink text-base font-semibold"
      >
        {t("title")}
      </h2>
      <p className="text-app-ink-muted mt-0.5 mb-4 text-sm">
        {t("description")}
      </p>
      <Checkbox
        label={t("allowAll")}
        checked={draft.allowAll}
        disabled={disabled}
        onChange={(event) => {
          setSaved(false);
          setDraft({ ...draft, allowAll: event.target.checked });
        }}
      />
      <fieldset
        disabled={disabled || draft.allowAll}
        className="border-app-border my-4 border-y py-4 disabled:opacity-60"
      >
        <legend className="sr-only">{t("stagesLegend")}</legend>
        <ul className="grid gap-3 sm:grid-cols-2">
          {OPTIONAL_STAGES.map((stage) => (
            <li key={stage}>
              <Checkbox
                label={t(`stages.${stage}`)}
                checked={draft.allowAll || draft.allowed[stage]}
                onChange={(event) => {
                  setSaved(false);
                  setDraft({
                    ...draft,
                    allowed: {
                      ...draft.allowed,
                      [stage]: event.target.checked,
                    },
                  });
                }}
              />
            </li>
          ))}
        </ul>
      </fieldset>
      {mutation.isError ? (
        <p role="alert" className="text-app-danger mb-3 text-sm">
          {getApiErrorMessage(mutation.error)}
        </p>
      ) : null}
      {canEdit ? (
        <div className="flex items-center gap-3">
          <Button
            variant="primary"
            loading={mutation.isPending}
            onClick={() => mutation.mutate(stageLimitsFromDraft(draft))}
          >
            {t("save")}
          </Button>
          {saved ? (
            <p role="status" className="text-app-ink-muted text-sm">
              {t("saved")}
            </p>
          ) : null}
        </div>
      ) : (
        <p className="text-app-ink-muted text-sm">{t("readOnly")}</p>
      )}
    </section>
  );
}
