import type { ReactNode } from "react";

export function SectionHeader({
  icon,
  label,
}: {
  icon: string;
  label: string;
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="bg-app-accent-soft text-app-accent flex h-6 w-6 shrink-0 items-center justify-center rounded-lg">
        <span
          className="material-symbols-outlined text-[14px]"
          aria-hidden="true"
        >
          {icon}
        </span>
      </span>
      <span className="text-app-accent text-xs font-semibold">{label}</span>
    </div>
  );
}

export function StatRow({
  label,
  value,
  subtle,
}: {
  label: string;
  value: ReactNode;
  subtle?: boolean;
}) {
  if (value === null || value === undefined || value === "") return null;
  return (
    <div className="flex items-center justify-between gap-2 py-0.5">
      <span
        className={`text-xs ${subtle ? "text-app-ink-subtle" : "text-app-ink-muted"}`}
      >
        {label}
      </span>
      <span className="text-app-ink text-xs font-medium">{value}</span>
    </div>
  );
}

export function WarningBanner({
  children,
  tone = "warning",
}: {
  children: ReactNode;
  tone?: "warning" | "neutral";
}) {
  const isNeutral = tone === "neutral";
  return (
    <div
      className={`flex items-start gap-1.5 rounded-lg border px-3 py-2 text-xs ${
        isNeutral
          ? "border-app-border bg-app-surface text-app-ink"
          : "border-app-warning/25 bg-app-warning-soft text-app-warning"
      }`}
    >
      <span
        className={`material-symbols-outlined shrink-0 text-[14px] ${
          isNeutral ? "text-app-ink-subtle" : "text-app-warning"
        }`}
        aria-hidden="true"
      >
        {isNeutral ? "info" : "warning"}
      </span>
      <span>{children}</span>
    </div>
  );
}
