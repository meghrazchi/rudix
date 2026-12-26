"use client";

import type { ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { IconButton } from "@/components/ui/IconButton";

export type NoticeTone = "info" | "success" | "warning" | "danger";

const LOOK = {
  info: { icon: Info, box: "border-app-border", ink: "text-app-ink-muted" },
  success: {
    icon: CheckCircle2,
    box: "border-app-border",
    ink: "text-app-success",
  },
  warning: {
    icon: AlertTriangle,
    box: "border-app-warning",
    ink: "text-app-warning",
  },
  danger: { icon: XCircle, box: "border-app-danger", ink: "text-app-danger" },
} as const;

/** One message in the page: result of an action, a warning or an error. */
export function Notice({
  tone,
  children,
  action,
  onDismiss,
}: {
  tone: NoticeTone;
  children: ReactNode;
  action?: ReactNode;
  onDismiss?: () => void;
}) {
  const t = useTranslations("adminKit");
  const { icon: Icon, box, ink } = LOOK[tone];
  return (
    <div
      role={
        tone === "danger" ? "alert" : tone === "success" ? "status" : undefined
      }
      className={clsx(
        "text-app-ink flex items-start gap-3 rounded-lg border px-4 py-3 text-sm",
        box,
      )}
    >
      <Icon
        aria-hidden="true"
        className={clsx("mt-0.5 h-4 w-4 shrink-0", ink)}
      />
      <div className="min-w-0 flex-1">{children}</div>
      {action}
      {onDismiss ? (
        <IconButton
          size="sm"
          label={t("dismiss")}
          icon={<X aria-hidden="true" className="h-4 w-4" />}
          onClick={onDismiss}
        />
      ) : null}
    </div>
  );
}

/** For settings the server stores but does not act on yet. */
export function NotAppliedNotice() {
  const t = useTranslations("adminKit");
  return <Notice tone="warning">{t("notApplied")}</Notice>;
}
