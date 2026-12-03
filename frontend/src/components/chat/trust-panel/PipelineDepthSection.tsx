import { useTranslations } from "next-intl";

import {
  SectionHeader,
  StatRow,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type {
  AdaptiveStageRecord,
  PipelineDepthRecord,
} from "@/lib/api/trust_metadata";

/**
 * Adaptive pipeline depth (R12-07): which optional checks ran or were skipped for this
 * question, and why. Hidden when adaptive depth is off (no record) or nothing was decided.
 */
export function PipelineDepthSection({
  pipelineDepth,
}: {
  pipelineDepth: PipelineDepthRecord | null;
}) {
  const t = useTranslations("chat.trustPanel.depth");
  if (pipelineDepth == null || pipelineDepth.decisions.length === 0) {
    return null;
  }

  const outcome = (record: AdaptiveStageRecord) => {
    const decision =
      record.decision === "capped"
        ? t("decision.capped", { count: record.max_sub_queries ?? 0 })
        : t(`decision.${record.decision}`);
    return `${decision} — ${t(`reason.${record.reason}`)}`;
  };

  return (
    <div className="space-y-2" data-testid="trust-pipeline-depth">
      <SectionHeader icon="tune" label={t("title")} />
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
        <StatRow
          label={t("complexity")}
          value={t(`level.${pipelineDepth.question_complexity}`)}
        />
        {pipelineDepth.decisions.map((record) => (
          <StatRow
            key={`${record.stage}-${record.decision}`}
            label={t(`stage.${record.stage}`)}
            value={outcome(record)}
          />
        ))}
      </div>
    </div>
  );
}
