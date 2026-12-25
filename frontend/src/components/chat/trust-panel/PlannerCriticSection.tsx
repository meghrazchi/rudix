import { useTranslations } from "next-intl";

import {
  SectionHeader,
  StatRow,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type {
  CriticWarningRecord,
  PlannerCriticRecord,
} from "@/lib/api/trust_metadata";

const KNOWN_STRATEGIES = new Set([
  "policy_lookup",
  "comparison",
  "legal_compliance",
  "table_heavy",
  "graph_assisted",
  "connector_search",
  "standard",
]);

const KNOWN_SEVERITIES = new Set(["none", "low", "medium", "high"]);

const CRITIC_SEVERITY_COLOR: Record<string, string> = {
  none: "text-app-success",
  low: "text-app-warning",
  medium: "text-app-warning",
  high: "text-app-danger",
};

const WARNING_SEVERITY_BADGE: Record<string, string> = {
  low: "inline-flex items-center rounded-md bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning border border-app-warning/25",
  medium:
    "inline-flex items-center rounded-md bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning border border-app-warning/25",
  high: "inline-flex items-center rounded-md bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger border border-app-danger/25",
};

export function PlannerCriticSection({
  plannerCritic,
}: {
  plannerCritic: PlannerCriticRecord | null;
}) {
  const t = useTranslations("chat.trustPanel");
  if (
    plannerCritic === null ||
    (plannerCritic.strategy === "standard" &&
      !plannerCritic.high_risk &&
      plannerCritic.critic_warnings.length === 0 &&
      !plannerCritic.refiner_applied)
  ) {
    return null;
  }

  const strategyLabel = KNOWN_STRATEGIES.has(plannerCritic.strategy)
    ? t(`pipeline.strategies.${plannerCritic.strategy}`)
    : plannerCritic.strategy;
  const severityColor =
    CRITIC_SEVERITY_COLOR[plannerCritic.critic_severity] ?? "text-app-ink";

  return (
    <div className="space-y-2">
      <SectionHeader icon="auto_awesome" label={t("pipeline.title")} />
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
        <StatRow label={t("pipeline.strategy")} value={strategyLabel} />
        {plannerCritic.high_risk ? (
          <StatRow label={t("pipeline.highRisk")} value={t("yes")} />
        ) : null}
        {plannerCritic.critic_severity !== "none" ? (
          <StatRow
            label={t("pipeline.criticSeverity")}
            value={
              <span className={`font-semibold ${severityColor}`}>
                {KNOWN_SEVERITIES.has(plannerCritic.critic_severity)
                  ? t(`pipeline.severity.${plannerCritic.critic_severity}`)
                  : plannerCritic.critic_severity}
              </span>
            }
          />
        ) : null}
        {plannerCritic.refiner_applied ? (
          <StatRow
            label={t("pipeline.refiner")}
            value={
              plannerCritic.draft_changed
                ? t("pipeline.refinerRevised")
                : t("pipeline.refinerNoChange")
            }
          />
        ) : null}
        {plannerCritic.unsupported_claims_removed > 0 ? (
          <StatRow
            label={t("pipeline.claimsRemoved")}
            value={plannerCritic.unsupported_claims_removed}
          />
        ) : null}
      </div>

      {plannerCritic.critic_warnings.length > 0 ? (
        <div className="mt-1 space-y-1">
          <p className="text-app-ink-subtle text-xs font-semibold">
            {t("pipeline.criticWarnings")}
          </p>
          <ul className="space-y-1">
            {plannerCritic.critic_warnings.map((w, i) => (
              <CriticWarningRow key={i} warning={w} />
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function CriticWarningRow({ warning }: { warning: CriticWarningRecord }) {
  const t = useTranslations("chat.trustPanel");
  const badgeClass =
    WARNING_SEVERITY_BADGE[warning.severity] ?? WARNING_SEVERITY_BADGE.low;
  return (
    <li className="text-app-ink flex items-start gap-2 text-xs">
      <span className="mt-0.5 shrink-0">
        <span className={badgeClass}>
          {KNOWN_SEVERITIES.has(warning.severity)
            ? t(`pipeline.severity.${warning.severity}`)
            : warning.severity}
        </span>
      </span>
      <span>
        <span className="text-app-ink font-medium">{warning.code}</span>
        {" — "}
        {warning.detail}
      </span>
    </li>
  );
}

// ---------------------------------------------------------------------------
// Retrieval method section (F341)
// ---------------------------------------------------------------------------
