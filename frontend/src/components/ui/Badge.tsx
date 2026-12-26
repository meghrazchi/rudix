import type { ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  XCircle,
} from "lucide-react";
import clsx from "clsx";

export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger";

const TONE_CLASS: Record<BadgeTone, string> = {
  neutral: "bg-app-muted text-app-ink-muted",
  accent: "bg-app-accent-soft text-app-accent",
  success: "bg-app-success-soft text-app-success",
  warning: "bg-app-warning-soft text-app-warning",
  danger: "bg-app-danger-soft text-app-danger",
};

export type BadgeProps = {
  tone?: BadgeTone;
  children: ReactNode;
};

/** Short label such as a role, a plan or a count. */
export function Badge({ tone = "neutral", children }: BadgeProps) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        TONE_CLASS[tone],
      )}
    >
      {children}
    </span>
  );
}

export type StatusTone = "neutral" | "success" | "warning" | "danger";

const STATUS_ICON = {
  neutral: CircleDashed,
  success: CheckCircle2,
  warning: AlertTriangle,
  danger: XCircle,
} as const;

export type StatusBadgeProps = {
  tone: StatusTone;
  /** The status in words, translated. Colour and icon only support it. */
  label: string;
};

/** State of a thing: icon, colour and always the word. */
export function StatusBadge({ tone, label }: StatusBadgeProps) {
  const Icon = STATUS_ICON[tone];
  return (
    <Badge tone={tone}>
      <Icon aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
      <span className="inline-block first-letter:uppercase">{label}</span>
    </Badge>
  );
}
