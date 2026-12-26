"use client";

import { useTranslations } from "next-intl";

import { StateText, type StateTone } from "@/components/admin/kit/StateText";
import type { ConflictSeverity, ConflictStatus } from "@/lib/api/conflicts";

export const SEVERITIES = [
  "security_risk",
  "blocking",
  "warning",
  "info",
] as const satisfies readonly ConflictSeverity[];

export const CONFLICT_STATUSES = [
  "open",
  "investigating",
  "resolved",
  "dismissed",
] as const satisfies readonly ConflictStatus[];

const TONES: Record<ConflictSeverity, StateTone> = {
  security_risk: "danger",
  blocking: "warning",
  warning: "warning",
  info: "neutral",
};

export function SeverityText({ severity }: { severity: ConflictSeverity }) {
  const t = useTranslations("adminPermissions");
  return (
    <StateText label={t(`severities.${severity}`)} tone={TONES[severity]} />
  );
}

/** "role_deny_overlap" as "Role deny overlap". */
export function conflictTypeName(type: string): string {
  const words = type.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}
