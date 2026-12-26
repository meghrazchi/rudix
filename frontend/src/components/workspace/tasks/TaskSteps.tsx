"use client";

import { useTranslations } from "next-intl";

import { formatDurationMs } from "@/components/workspace/tasks/task-format";
import {
  DetailRow,
  FieldList,
  RowList,
  TaskStatus,
} from "@/components/workspace/tasks/TaskParts";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

type Step = AgentRunDetailResponse["steps"][number];
type ToolCall = AgentRunDetailResponse["tool_calls"][number];

function RowSummary({
  name,
  status,
  durationMs,
  error,
}: {
  name: string;
  status: string;
  durationMs?: number | null;
  error?: string | null;
}) {
  return (
    <>
      <span className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <bdi className="text-app-ink font-medium break-all">{name}</bdi>
        <TaskStatus status={status} />
        {durationMs == null ? null : (
          <bdi className="text-app-ink-subtle">
            {formatDurationMs(durationMs)}
          </bdi>
        )}
      </span>
      {error ? <span className="text-app-danger block">{error}</span> : null}
    </>
  );
}

function hasFields(value: Record<string, unknown> | null | undefined) {
  return Object.keys(value ?? {}).length > 0;
}

/** The steps the agent took, each with what went in and what came out. */
export function StepList({ steps }: { steps: Step[] }) {
  const t = useTranslations("agentWorkspace");
  return (
    <RowList>
      {steps.map((step) => (
        <li key={step.step_id}>
          <DetailRow
            summary={
              <RowSummary
                name={step.step_name}
                status={step.status}
                durationMs={step.duration_ms}
                error={step.error_message}
              />
            }
          >
            {hasFields(step.inputs) || hasFields(step.outputs) ? (
              <>
                <FieldList title={t("inputs")} data={step.inputs} />
                <FieldList title={t("outputs")} data={step.outputs} />
              </>
            ) : null}
          </DetailRow>
        </li>
      ))}
    </RowList>
  );
}

/** The tools the agent used, with their sizes, results and errors. */
export function ToolCallList({ toolCalls }: { toolCalls: ToolCall[] }) {
  const t = useTranslations("agentWorkspace");
  return (
    <RowList>
      {toolCalls.map((call) => {
        const facts: [string, string | null][] = [
          [t("surface"), call.surface],
          [t("effect"), call.effect_policy],
          [
            t("inputShort"),
            call.input_size_bytes == null ? null : `${call.input_size_bytes}B`,
          ],
          [
            t("outputShort"),
            call.output_size_bytes == null
              ? null
              : `${call.output_size_bytes}B`,
          ],
        ];
        return (
          <li key={call.tool_call_id}>
            <DetailRow
              summary={
                <RowSummary
                  name={call.tool_name}
                  status={call.status}
                  durationMs={call.latency_ms}
                />
              }
            >
              <dl className="flex flex-wrap gap-x-6 gap-y-1">
                {facts.map(([label, value]) =>
                  value === null ? null : (
                    <div key={label} className="flex gap-1.5">
                      <dt className="text-app-ink-subtle">{label}:</dt>
                      <dd className="text-app-ink">
                        <bdi>{value}</bdi>
                      </dd>
                    </div>
                  ),
                )}
              </dl>
              <FieldList title={t("outputs")} data={call.output} />
              <FieldList title={t("error")} data={call.error} />
            </DetailRow>
          </li>
        );
      })}
    </RowList>
  );
}
