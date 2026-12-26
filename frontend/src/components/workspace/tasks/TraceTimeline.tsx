"use client";

import { useLocale, useTranslations } from "next-intl";

import {
  StatusText,
  type StatusTextTone,
} from "@/components/documents/StatusText";
import { formatDurationMs } from "@/components/workspace/tasks/task-format";
import {
  DetailRow,
  FieldList,
  RowList,
} from "@/components/workspace/tasks/TaskParts";
import type { SupportedLocale } from "@/i18n/routing";
import type { AgentTraceEvent } from "@/lib/api/agent";
import { formatDateTime } from "@/lib/i18n-format";

const EVENT_TONE: Record<string, StatusTextTone> = {
  run_failed: "danger",
  step_failed: "danger",
  approval_requested: "warning",
};

function textField(data: AgentTraceEvent["data"], key: string): string | null {
  const field = data[key];
  return typeof field === "string" && field.trim() ? field : null;
}

function durationOf(data: AgentTraceEvent["data"]): number | null {
  const duration = data.duration_ms ?? data.latency_ms;
  return typeof duration === "number" && Number.isFinite(duration)
    ? duration
    : null;
}

function EventSummary({ event }: { event: AgentTraceEvent }) {
  const t = useTranslations("agentWorkspace.trace.events");
  const locale = useLocale() as SupportedLocale;
  const { data, event_type: type, timestamp } = event;
  const name = textField(data, "step_name") ?? textField(data, "tool_name");
  const duration = durationOf(data);
  const error = textField(data, "error_message");
  const hasTime = !Number.isNaN(new Date(timestamp).getTime());
  return (
    <>
      <span className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <span className="text-app-ink font-medium">
          <StatusText
            tone={EVENT_TONE[type] ?? "neutral"}
            label={t.has(type) ? t(type) : type}
          />
        </span>
        {name ? (
          <bdi className="text-app-ink font-mono text-xs">{name}</bdi>
        ) : null}
        {duration === null ? null : (
          <bdi className="text-app-ink-subtle">
            {formatDurationMs(duration)}
          </bdi>
        )}
        {hasTime ? (
          <time dateTime={timestamp} className="text-app-ink-subtle">
            {formatDateTime(timestamp, locale)}
          </time>
        ) : null}
      </span>
      {error ? <span className="text-app-danger block">{error}</span> : null}
    </>
  );
}

/** What happened, in order; a row with data opens to show it. */
export function TraceTimeline({ events }: { events: AgentTraceEvent[] }) {
  return (
    <RowList>
      {events.map((event, index) => (
        <li key={index}>
          <DetailRow summary={<EventSummary event={event} />}>
            {Object.keys(event.data).length > 0 ? (
              <FieldList data={event.data as Record<string, unknown>} />
            ) : null}
          </DetailRow>
        </li>
      ))}
    </RowList>
  );
}
