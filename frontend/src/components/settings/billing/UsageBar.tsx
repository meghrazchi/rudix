"use client";

import clsx from "clsx";
import { useTranslations } from "next-intl";

import { useFigures } from "@/components/admin/insights/use-figures";

/** From this share of a limit the bar says that it is getting tight. */
export const TIGHT = 0.8;

/** One limit: what it is, how much is used, and a bar when there is a limit. */
export function UsageBar({
  label,
  used,
  limit,
  format,
}: {
  label: string;
  used: number;
  /** Null means no limit. */
  limit: number | null;
  format: (value: number) => string;
}) {
  const t = useTranslations("settings.billing.limits");
  const { percent } = useFigures();
  const share = limit === null ? null : limit > 0 ? used / limit : 1;
  const tone =
    share === null || share < TIGHT
      ? { bar: "bg-app-accent", text: "text-app-ink-muted" }
      : share < 1
        ? { bar: "bg-app-warning", text: "text-app-warning" }
        : { bar: "bg-app-danger", text: "text-app-danger" };
  return (
    <li>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 text-sm">
        <span className="text-app-ink font-medium">{label}</span>
        <span className="text-app-ink-muted tabular-nums">
          {limit === null
            ? t("noLimit", { used: format(used) })
            : t("ofLimit", { used: format(used), limit: format(limit) })}
        </span>
      </div>
      {share === null ? null : (
        <div className="mt-2 flex items-center gap-3">
          <div
            role="progressbar"
            aria-label={label}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.min(100, Math.round(share * 100))}
            className="bg-app-muted h-1.5 min-w-0 flex-1 overflow-hidden rounded-full"
          >
            <div
              className={clsx("h-full rounded-full", tone.bar)}
              style={{ width: `${Math.min(100, share * 100)}%` }}
            />
          </div>
          <span className={clsx("text-sm tabular-nums", tone.text)}>
            {share >= 1 ? t("reached") : percent(share)}
          </span>
        </div>
      )}
    </li>
  );
}
