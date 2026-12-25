"use client";

import { ClipboardList } from "lucide-react";
import { z } from "zod";
import { type AuditEvent } from "@/lib/api/security";
import { type AppRole } from "@/lib/auth-session";
import { useAuthSession } from "@/lib/use-auth-session";

export function trimToNull(value: string | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed && trimmed.length > 0 ? trimmed : null;
}

export function isAdminLike(role: AppRole | null | undefined): boolean {
  return role === "owner" || role === "admin";
}

export function formatAuthProvider(raw: string | undefined): string {
  if (!raw?.trim()) return "app";
  return raw
    .trim()
    .split(/[\s_-]+/)
    .map((p) => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase())
    .join(" ");
}

export function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "Unknown";
  try {
    return new Date(value).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return value;
  }
}

export function formatExpiryMs(ms: number | null): string {
  if (!ms) return "Unknown";
  const now = Date.now();
  if (ms < now) return "Expired";
  const diff = ms - now;
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 60) return `${minutes}m remaining`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h remaining`;
  return `${Math.floor(hours / 24)}d remaining`;
}

export function fromList(list: string[]): string {
  return list.join(", ");
}

export function toList(csv: string): string[] {
  return csv
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

// ── Shared sub-components ─────────────────────────────────────────────────────

export function SectionHeader({
  icon: Icon,
  title,
  badge,
}: {
  icon: React.ElementType;
  title: string;
  badge?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex items-center justify-between">
      <div className="flex items-center gap-3">
        <Icon size={20} className="text-app-accent" aria-hidden="true" />
        <h2 className="text-app-ink text-lg font-semibold">{title}</h2>
      </div>
      {badge}
    </div>
  );
}

export function DeploymentControlledBadge({ label }: { label: string }) {
  return (
    <span
      className="text-app-ink-muted inline-flex items-center text-[13px] font-semibold"
      aria-label="Deployment-controlled"
    >
      {label}
    </span>
  );
}

export function UnavailableRow({
  label,
  description,
  notAvailableMsg,
  unavailableLabel,
}: {
  label: string;
  description?: string;
  notAvailableMsg: string;
  unavailableLabel: string;
}) {
  return (
    <div
      className="border-app-border flex items-start justify-between gap-4 rounded-lg border border-dashed px-4 py-3 opacity-70"
      aria-label={`${label} unavailable`}
    >
      <div>
        <p className="text-app-ink text-sm font-semibold">{label}</p>
        {description && (
          <p className="text-app-ink text-[13px]">{description}</p>
        )}
        <p className="text-app-ink-muted mt-1 text-[13px]">{notAvailableMsg}</p>
      </div>
      <span className="border-app-border text-app-ink-muted shrink-0 rounded-lg border border-dashed px-3 py-1.5 text-sm">
        {unavailableLabel}
      </span>
    </div>
  );
}

export type SaveState = { tone: "success" | "error"; message: string } | null;

export function SaveFeedback({ state }: { state: SaveState }) {
  if (!state) return null;
  const cls =
    state.tone === "success"
      ? "rounded-lg border border-app-success bg-app-success-soft px-3 py-2 text-sm text-app-success"
      : "rounded-lg border border-app-danger bg-app-danger-soft px-3 py-2 text-sm text-app-danger";
  return <p className={cls}>{state.message}</p>;
}

export function ToggleSwitch({
  id,
  checked,
  onChange,
  disabled,
}: {
  id?: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      id={id}
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={[
        "relative flex h-6 w-12 shrink-0 items-center rounded-full px-1 transition-colors",
        checked ? "bg-app-accent" : "bg-app-muted",
        disabled ? "cursor-not-allowed opacity-60" : "",
      ].join(" ")}
    >
      <div
        className={[
          "bg-app-surface h-4 w-4 rounded-full transition-transform",
          checked ? "translate-x-6" : "translate-x-0",
        ].join(" ")}
      />
    </button>
  );
}

export function FieldLabel({
  htmlFor,
  children,
}: {
  htmlFor?: string;
  children: React.ReactNode;
}) {
  return (
    <label
      htmlFor={htmlFor}
      className="text-app-ink block text-[13px] font-semibold"
    >
      {children}
    </label>
  );
}

export function BoolBadge({
  value,
  yesLabel,
  noLabel,
}: {
  value: boolean;
  yesLabel: string;
  noLabel: string;
}) {
  return (
    <span
      className={
        value
          ? "bg-app-success-soft text-app-success inline-flex rounded-full px-2 py-0.5 text-[13px] font-semibold"
          : "bg-app-muted text-app-ink inline-flex rounded-full px-2 py-0.5 text-[13px] font-semibold"
      }
    >
      {value ? yesLabel : noLabel}
    </span>
  );
}

// ── Security posture card ─────────────────────────────────────────────────────

export type PostureCardProps = {
  icon: React.ElementType;
  label: string;
  status: boolean | null;
  detail: string;
  activeLabel: string;
  inactiveLabel: string;
  unknownLabel: string;
};

export function SecurityPostureCard({
  icon: Icon,
  label,
  status,
  detail,
  activeLabel,
  inactiveLabel,
  unknownLabel,
}: PostureCardProps) {
  const borderColor =
    status === true
      ? "border-l-emerald-500"
      : status === false
        ? "border-l-rose-400"
        : "border-l-[#c7c4d8]";
  const iconColor =
    status === true
      ? "text-app-success"
      : status === false
        ? "text-app-danger"
        : "text-app-ink-muted";

  return (
    <div
      className={`border-l-4 ${borderColor} border-app-border bg-app-subtle rounded-lg border px-4 py-3`}
    >
      <div className="mb-1 flex items-center gap-2">
        <Icon size={16} className={iconColor} aria-hidden="true" />
        <p className="text-app-ink text-sm font-semibold">{label}</p>
        {status !== null && (
          <span
            className={
              status
                ? "text-app-success ms-auto text-[13px] font-semibold"
                : "text-app-danger ms-auto text-[13px] font-semibold"
            }
          >
            {status ? activeLabel : inactiveLabel}
          </span>
        )}
        {status === null && (
          <span className="text-app-ink-muted ms-auto text-[13px] font-semibold">
            {unknownLabel}
          </span>
        )}
      </div>
      <p className="text-app-ink text-[13px]">{detail}</p>
    </div>
  );
}

// ── Audit event preview ───────────────────────────────────────────────────────

export function AuditEventPreview({ event }: { event: AuditEvent }) {
  return (
    <div className="border-app-border bg-app-subtle flex items-start gap-3 rounded-lg border px-4 py-3">
      <ClipboardList
        size={16}
        className="text-app-ink-muted mt-0.5 shrink-0"
        aria-hidden="true"
      />
      <div className="min-w-0">
        <p className="text-app-ink truncate text-sm font-semibold">
          {event.summary}
        </p>
        <p className="text-app-ink text-[13px]">
          {event.actor_email ?? "System"} &middot;{" "}
          {formatTimestamp(event.created_at)}
        </p>
      </div>
    </div>
  );
}

// ── Login policy form schema ──────────────────────────────────────────────────

export const loginPolicySchema = z.object({
  domainAllowlist: z.string().trim(),
  sessionTimeoutHours: z.string(),
  ssoRequired: z.boolean(),
  inviteOnly: z.boolean(),
  mfaRequired: z.boolean(),
  // 0.9.0 (R09-02): days members without a factor may still sign in.
  mfaGraceDays: z.string().regex(/^\d{1,2}$/),
});

export type LoginPolicyFormValues = z.infer<typeof loginPolicySchema>;

export type SecuritySession = ReturnType<
  typeof useAuthSession
>["state"]["session"];
