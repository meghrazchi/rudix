"use client";

import { useTranslations } from "next-intl";

import type { ActivityTimelineStep } from "@/lib/chat-websocket";

type ActivityTimelineProps = {
  steps: ActivityTimelineStep[];
};

const STATE_ICON: Record<ActivityTimelineStep["state"], string> = {
  pending: "radio_button_unchecked",
  running: "pending",
  success: "check_circle",
  warning: "warning",
  failed: "cancel",
  skipped: "remove_circle",
};

const STATE_COLOR: Record<ActivityTimelineStep["state"], string> = {
  pending: "text-app-ink-subtle",
  running: "text-app-accent",
  success: "text-app-success",
  warning: "text-app-warning",
  failed: "text-app-danger",
  skipped: "text-app-ink-subtle",
};

const ICON_FILL: Record<ActivityTimelineStep["state"], boolean> = {
  pending: false,
  running: true,
  success: true,
  warning: true,
  failed: true,
  skipped: true,
};

export function ActivityTimeline({ steps }: ActivityTimelineProps) {
  const t = useTranslations("chat.activity");
  if (steps.length === 0) return null;

  const visibleSteps = steps.filter((s) => s.state !== "skipped");

  if (visibleSteps.length === 0) return null;

  return (
    <div
      className="text-sm"
      aria-label={t("timelineAria")}
      role="status"
      aria-live="polite"
    >
      <ul className="space-y-1" aria-label={t("stepsAria")}>
        {visibleSteps.map((step) => (
          <ActivityStep key={step.stepKey} step={step} />
        ))}
      </ul>
    </div>
  );
}

function ActivityStep({ step }: { step: ActivityTimelineStep }) {
  const t = useTranslations("chat.activity");
  const iconName = STATE_ICON[step.state];
  const colorClass = STATE_COLOR[step.state];
  const fill = ICON_FILL[step.state];
  const isRunning = step.state === "running";

  return (
    <li className="flex items-center gap-2 text-sm">
      <span
        className={`material-symbols-outlined shrink-0 text-[16px] ${colorClass} ${isRunning ? "animate-pulse" : ""}`}
        aria-hidden="true"
        style={fill ? { fontVariationSettings: "'FILL' 1" } : undefined}
      >
        {iconName}
      </span>
      <span
        className={`font-medium ${isRunning ? "text-app-ink" : step.state === "skipped" || step.state === "pending" ? "text-app-ink-subtle" : "text-app-ink"}`}
      >
        {step.label}
      </span>
      {step.detail && (
        <span className="text-app-ink-muted">&mdash; {step.detail}</span>
      )}
      {step.durationMs != null && step.state === "success" && (
        <span className="text-app-ink-subtle ms-auto shrink-0 text-xs">
          {step.durationMs < 1000
            ? t("milliseconds", { value: step.durationMs })
            : t("seconds", { value: (step.durationMs / 1000).toFixed(1) })}
        </span>
      )}
    </li>
  );
}
