"use client";

import { useState } from "react";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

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
    <section
      aria-labelledby="stage-limits-title"
      className="rounded-lg border border-gray-200 p-4 dark:border-gray-700"
    >
      <h2
        id="stage-limits-title"
        className="text-base font-semibold text-gray-900 dark:text-gray-100"
      >
        {t("title")}
      </h2>
      <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
        {t("description")}
      </p>

      <label className="mt-4 flex items-center gap-2 text-sm font-medium text-gray-800 dark:text-gray-200">
        <input
          type="checkbox"
          checked={draft.allowAll}
          disabled={disabled}
          onChange={(e) => {
            setSaved(false);
            setDraft({ ...draft, allowAll: e.target.checked });
          }}
        />
        {t("allowAll")}
      </label>

      <fieldset className="mt-3" disabled={disabled || draft.allowAll}>
        <legend className="sr-only">{t("stagesLegend")}</legend>
        <ul className="grid gap-2 sm:grid-cols-2">
          {OPTIONAL_STAGES.map((stage) => (
            <li key={stage}>
              <label className="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300">
                <input
                  type="checkbox"
                  checked={draft.allowAll || draft.allowed[stage]}
                  onChange={(e) => {
                    setSaved(false);
                    setDraft({
                      ...draft,
                      allowed: { ...draft.allowed, [stage]: e.target.checked },
                    });
                  }}
                />
                {t(`stages.${stage}`)}
              </label>
            </li>
          ))}
        </ul>
      </fieldset>

      {mutation.isError ? (
        <p role="alert" className="mt-3 text-sm text-red-600">
          {getApiErrorMessage(mutation.error)}
        </p>
      ) : null}
      {saved ? (
        <p role="status" className="mt-3 text-sm text-emerald-700">
          {t("saved")}
        </p>
      ) : null}

      {canEdit ? (
        <button
          type="button"
          className="mt-4 rounded bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          disabled={mutation.isPending}
          onClick={() => mutation.mutate(stageLimitsFromDraft(draft))}
        >
          {mutation.isPending ? t("saving") : t("save")}
        </button>
      ) : (
        <p className="mt-3 text-xs text-gray-500">{t("readOnly")}</p>
      )}
    </section>
  );
}
