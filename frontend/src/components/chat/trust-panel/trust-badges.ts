import type { TrustT } from "@/components/chat/trust-panel/trust-types";

export type TrustLevel = "high" | "medium" | "low" | "warning" | "not_found";

export function trustLevelBadge(
  level: TrustLevel,
  t: TrustT,
): {
  label: string;
  cls: string;
  icon: string;
} {
  if (level === "high")
    return {
      label: t("level.high"),
      icon: "check_circle",
      cls: "inline-flex items-center gap-1 text-xs font-medium text-app-success",
    };
  if (level === "medium")
    return {
      label: t("level.medium"),
      icon: "check_circle",
      cls: "inline-flex items-center gap-1 rounded-md border border-app-warning/25 bg-app-warning-soft px-2 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (level === "warning")
    return {
      label: t("level.warning"),
      icon: "warning",
      cls: "inline-flex items-center gap-1 rounded-md border border-app-warning/25 bg-app-warning-soft px-2 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (level === "not_found")
    return {
      label: t("level.notFound"),
      icon: "search_off",
      cls: "inline-flex items-center gap-1 text-xs font-medium text-app-ink-muted",
    };
  return {
    label: t("level.low"),
    icon: "error",
    cls: "inline-flex items-center gap-1 rounded-md border border-app-danger/25 bg-app-danger-soft px-2 py-0.5 text-xs font-semibold text-app-danger",
  };
}

export function trustStatusBadge(
  status: string | null | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (!status || status === "uploaded") return null;
  if (status === "trusted")
    return {
      label: t("badge.trusted"),
      cls: "text-xs font-medium text-app-success",
    };
  if (status === "stale")
    return {
      label: t("badge.stale"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (status === "revoked" || status === "deleted")
    return {
      label: t(status === "revoked" ? "badge.revoked" : "badge.deleted"),
      cls: "rounded-md border border-app-danger/25 bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
    };
  return {
    label: status.charAt(0).toUpperCase() + status.slice(1),
    cls: "text-xs font-medium text-app-ink-muted",
  };
}

export function ocrBadge(
  quality: string | null | undefined,
  warn: boolean | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (!warn && (!quality || quality === "high" || quality === "not_required"))
    return null;
  if (quality === "low" || quality === "failed" || warn)
    return {
      label: t("badge.ocrLow"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (quality === "medium")
    return {
      label: t("badge.ocrMedium"),
      cls: "text-xs font-medium text-app-ink-muted",
    };
  return null;
}

export function tableExtractionBadge(
  warn: boolean | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (!warn) return null;
  return {
    label: t("badge.tableLow"),
    cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
  };
}

export function extractionQualityBadge(
  quality: string | null | undefined,
  warn: boolean | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (!warn) return null;
  const label =
    quality === "corrupted"
      ? t("badge.corrupted")
      : quality === "unsupported"
        ? t("badge.unsupportedFormat")
        : quality === "encrypted"
          ? t("badge.encrypted")
          : t("badge.extractionIssue");
  return {
    label,
    cls: "rounded-md border border-app-danger/25 bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
  };
}

export function processingWarningBadge(
  warn: boolean | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (!warn) return null;
  return {
    label: t("badge.processingIncomplete"),
    cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
  };
}

export function answerModeBadge(
  mode: "grounded" | "guidance" | null | undefined,
  t: TrustT,
): { label: string; cls: string; icon: string } | null {
  if (mode === "guidance")
    return {
      label: t("badge.guidance"),
      icon: "tips_and_updates",
      cls: "inline-flex items-center gap-1 text-xs font-medium text-app-ink",
    };
  return null;
}

export function freshnessBadge(
  state: string | null | undefined,
  staleWarn: boolean | undefined,
  expiredWarn: boolean | undefined,
  unreviewedWarn: boolean | undefined,
  deprecatedWarn: boolean | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  const effective =
    state ??
    (expiredWarn
      ? "expired"
      : staleWarn
        ? "stale"
        : unreviewedWarn
          ? "unreviewed"
          : deprecatedWarn
            ? "deprecated"
            : null);
  if (!effective || effective === "current" || effective === "unknown")
    return null;
  if (effective === "stale")
    return {
      label: t("badge.stale"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (effective === "expired")
    return {
      label: t("badge.expired"),
      cls: "rounded-md border border-app-danger/25 bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
    };
  if (effective === "deprecated")
    return {
      label: t("badge.deprecated"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (effective === "draft")
    return {
      label: t("badge.draft"),
      cls: "text-xs font-medium text-app-ink-muted",
    };
  if (effective === "unreviewed")
    return {
      label: t("badge.unreviewed"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  return null;
}

export function conflictBadge(
  status: "preferred" | "conflicting" | "neutral" | null | undefined,
  t: TrustT,
): { label: string; cls: string } | null {
  if (status === "preferred")
    return {
      label: t("badge.preferred"),
      cls: "text-xs font-medium text-app-success",
    };
  if (status === "conflicting")
    return {
      label: t("badge.conflicting"),
      cls: "rounded-md border border-app-danger/25 bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
    };
  return null;
}

export function claimSupportBadge(
  status:
    | "supported"
    | "partially_supported"
    | "unsupported"
    | "unverifiable"
    | "conflicting"
    | "not_enough_evidence",
  t: TrustT,
): { label: string; cls: string } {
  if (status === "supported")
    return {
      label: t("badge.supported"),
      cls: "text-xs font-medium text-app-success",
    };
  if (status === "partially_supported")
    return {
      label: t("badge.partial"),
      cls: "rounded-md border border-app-warning/25 bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  if (status === "unverifiable")
    return {
      label: t("badge.unverifiable"),
      cls: "text-xs font-medium text-app-ink-muted",
    };
  return {
    label: t("badge.unsupported"),
    cls: "rounded-md border border-app-danger/25 bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
  };
}
