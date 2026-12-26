"use client";

import { MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { nextSyncAt } from "@/components/connectors/detail/connection-format";
import { useFrequencyLabel } from "@/components/connectors/detail/use-frequency-label";
import { MenuItem } from "@/components/documents/MenuItem";
import { Popover } from "@/components/ui/Popover";
import { Switch } from "@/components/ui/Switch";
import type { SupportedLocale } from "@/i18n/routing";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import { formatDateTime } from "@/lib/i18n-format";

/** One schedule: how often, when next, on or off, and its menu. */
export function ScheduleRow({
  job,
  runs,
  isPending,
  isBlocked,
  isSyncing,
  onSwitch,
  onChange,
  onRemove,
}: {
  job: SyncJob;
  runs: SyncRun[];
  isPending: boolean;
  /** Permissions not confirmed or not connected: nothing may start. */
  isBlocked: boolean;
  isSyncing: boolean;
  onSwitch: (on: boolean) => void;
  onChange: () => void;
  onRemove: () => void;
}) {
  const t = useTranslations("connectors.detail");
  const locale = useLocale() as SupportedLocale;
  const frequencyLabel = useFrequencyLabel();
  const label = frequencyLabel(job);
  const isOn = job.status === "active";
  const next = nextSyncAt(job, runs);
  const facts = [
    !isOn
      ? t("schedule.off")
      : !next
        ? null
        : new Date(next) <= new Date()
          ? t("time.dueNow")
          : t("schedule.next", { date: formatDateTime(next, locale) }),
    job.name === label ? null : job.name,
  ].filter(Boolean);

  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <div className="min-w-0 flex-1 break-words">
        <Switch
          label={label}
          description={facts.join(", ") || undefined}
          checked={isOn}
          disabled={isPending || (isBlocked && !isOn)}
          onCheckedChange={onSwitch}
        />
        {job.error_message ? (
          <p className="text-app-danger mt-1 text-sm">{job.error_message}</p>
        ) : null}
      </div>
      <Popover
        size="sm"
        label={t("schedule.menu", { name: label })}
        icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
      >
        {(close) => (
          <div className="w-60 p-1">
            <MenuItem
              icon={<Pencil aria-hidden="true" />}
              label={t(isSyncing ? "schedule.changeLater" : "schedule.change")}
              disabled={isSyncing || isBlocked}
              onClick={() => {
                close();
                onChange();
              }}
            />
            <MenuItem
              danger
              icon={<Trash2 aria-hidden="true" />}
              label={t("schedule.remove")}
              onClick={() => {
                close();
                onRemove();
              }}
            />
          </div>
        )}
      </Popover>
    </li>
  );
}
