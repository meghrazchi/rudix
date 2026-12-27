"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import type { StateTone } from "@/components/admin/kit/StateText";
import type { Automation } from "@/lib/api/automations";

const REASONS = [
  "paused_by_user",
  "paused_by_admin",
  "ended",
  "failing",
  "source_removed",
  "place_not_readable",
  "recipe_not_allowed",
  "settings_invalid",
  "owner_left",
  "owner_not_allowed",
  "taken_over",
  "imported",
] as const;
const OUTCOMES = [
  "news",
  "nothing_new",
  "budget_reached",
  "quota_reached",
  "missed",
  "previous_active",
] as const;
/** Endings where the person has nothing to do. */
const FINE: readonly string[] = [
  "news",
  "nothing_new",
  "missed",
  "previous_active",
];

export type StateInput = Pick<
  Automation,
  "status" | "pause_reason" | "last_outcome"
> & { unused?: boolean };

/** State of an automation in one or two words; colour only for a problem. */
export function useStateText(): (automation: StateInput) => {
  label: string;
  tone: StateTone;
} {
  const t = useTranslations("automations.state");
  return useCallback(
    ({ status, pause_reason: reason, last_outcome: outcome, unused }) => {
      if (status === "paused") {
        if (reason === "paused_by_user") {
          return { label: t("paused"), tone: "neutral" };
        }
        return reason === "ended"
          ? { label: t("ended"), tone: "neutral" }
          : { label: t("attention"), tone: "warning" };
      }
      if (outcome && !FINE.includes(outcome)) {
        return { label: t("attention"), tone: "warning" };
      }
      return { label: t(unused ? "unread" : "on"), tone: "neutral" };
    },
    [t],
  );
}

/** How a run ended, or why it is paused. Unknown codes are one sentence. */
export function useOutcomeText(): (code: string) => string {
  const t = useTranslations("automations");
  return useCallback(
    (code) => {
      const reason = REASONS.find((known) => known === code);
      if (reason) return t(`reason.${reason}`);
      const outcome = OUTCOMES.find((known) => known === code);
      return t(`outcome.${outcome ?? "failed"}`);
    },
    [t],
  );
}
