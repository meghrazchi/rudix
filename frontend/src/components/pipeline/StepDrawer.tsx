"use client";

import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { Disclosure, Facts } from "@/components/admin/kit/Section";
import {
  STEP_TONE,
  useDuration,
  useStepWords,
} from "@/components/pipeline/pipeline-steps";
import { Drawer, SectionState, StatusBadge } from "@/components/ui";
import type { SupportedLocale } from "@/i18n/routing";
import {
  fetchPipelineNodeDetail,
  type PipelineNode,
  type PipelineNodeDetailResponse,
} from "@/lib/api/pipeline";
import { queryKeys } from "@/lib/api/query";
import { formatDateTime } from "@/lib/i18n-format";

const GROUPS = ["metrics", "inputs", "outputs", "config"] as const;

const asText = (value: unknown) =>
  typeof value === "object" && value !== null
    ? JSON.stringify(value)
    : String(value ?? "-");

/** Names and values of the server, for people who look for a cause. */
function Values({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className="space-y-2 text-sm" dir="ltr">
      {Object.entries(values).map(([name, value]) => (
        <div key={name} className="grid gap-x-4 sm:grid-cols-[40%_1fr]">
          <dt className="text-app-ink-subtle break-words">
            {name.replaceAll("_", " ")}
          </dt>
          <dd className="text-app-ink break-words">{asText(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

function Details({ detail }: { detail: PipelineNodeDetailResponse }) {
  const t = useTranslations("pipeline.step");
  // The measurements are part of the result; they show once.
  const outputs = { ...detail.outputs };
  delete outputs.metrics;
  const groups = { ...detail, outputs };
  const filled = GROUPS.filter((name) => Object.keys(groups[name]).length > 0);
  return (
    <>
      {detail.error_message ? (
        <p
          role="alert"
          className="bg-app-danger-soft text-app-ink rounded-lg px-4 py-3 break-words"
        >
          {detail.error_message}
        </p>
      ) : null}
      {filled.length === 0 && detail.logs.length === 0 ? (
        <p className="text-app-ink-muted">{t("noMore")}</p>
      ) : null}
      <div>
        {filled.map((name) => (
          <Disclosure key={name} label={t(name)}>
            <Values values={groups[name]} />
          </Disclosure>
        ))}
        {detail.logs.length > 0 ? (
          <Disclosure label={t("logs")}>
            <ul dir="ltr" className="space-y-1 font-mono text-xs break-words">
              {detail.logs.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ul>
          </Disclosure>
        ) : null}
      </div>
    </>
  );
}

/** One step: when it ran, what went wrong, and its details on request. */
export function StepDrawer({
  runId,
  step,
  onClose,
}: {
  runId: string;
  step: PipelineNode;
  onClose: () => void;
}) {
  const t = useTranslations("pipeline.step");
  const locale = useLocale() as SupportedLocale;
  const words = useStepWords();
  const duration = useDuration();
  const detail = useQuery({
    queryKey: queryKeys.pipeline.node(runId, step.id),
    queryFn: () => fetchPipelineNodeDetail(runId, step.id),
  });
  const time = (value: string | null) =>
    value ? formatDateTime(value, locale) : "-";
  return (
    <Drawer open onClose={onClose} title={words.step(step.id, step.label)}>
      <div className="space-y-5">
        <StatusBadge
          tone={STEP_TONE[step.status]}
          label={words.status(step.status)}
        />
        <Facts
          items={[
            { label: t("started"), value: time(step.started_at) },
            { label: t("completed"), value: time(step.completed_at) },
            { label: t("duration"), value: duration(step.duration_ms) },
          ]}
        />
        <SectionState
          isLoading={detail.isPending}
          error={detail.error}
          onRetry={() => void detail.refetch()}
        >
          {detail.data ? <Details detail={detail.data} /> : null}
        </SectionState>
      </div>
    </Drawer>
  );
}
