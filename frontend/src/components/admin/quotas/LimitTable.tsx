"use client";

import clsx from "clsx";
import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { useFigures } from "@/components/admin/insights/use-figures";
import { usedShare } from "@/components/admin/quotas/quota-values";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import type { QuotaUsageItem } from "@/lib/api/quotas";

/** What is used of every limit; the name opens the limit for a change. */
export function LimitTable({
  items,
  onOpen,
}: {
  items: readonly QuotaUsageItem[];
  onOpen: (item: QuotaUsageItem) => void;
}) {
  const t = useTranslations("adminQuotas");
  const { nameOf, amount } = useQuotaLabels();
  const limit = (item: QuotaUsageItem, value: number | null) =>
    value === null ? t("values.noLimit") : amount(item.quota_type, value);
  return (
    <FigureTable
      label={t("table")}
      rows={items}
      rowId={(item) => item.quota_type}
      onRowOpen={onOpen}
      columns={[
        {
          id: "name",
          header: t("fields.quotaType"),
          cell: (item) => nameOf(item.quota_type),
        },
        {
          id: "used",
          header: t("fields.currentUsage"),
          cell: (item) => <Used item={item} />,
        },
        {
          id: "warn",
          header: t("fields.softLimit"),
          wideOnly: true,
          align: "end",
          cell: (item) => limit(item, item.soft_limit),
        },
        {
          id: "stop",
          header: t("fields.hardLimit"),
          align: "end",
          cell: (item) => limit(item, item.hard_limit),
        },
        {
          id: "reset",
          header: t("fields.resetWindow"),
          wideOnly: true,
          cell: (item) => t(`resetWindows.${item.reset_window}`),
        },
      ]}
    />
  );
}

function Used({ item }: { item: QuotaUsageItem }) {
  const t = useTranslations("adminQuotas.statuses");
  const figures = useFigures();
  const { amount } = useQuotaLabels();
  const share = usedShare(item);
  const state = item.over_hard_limit
    ? "overLimit"
    : item.over_soft_limit
      ? "softExceeded"
      : item.near_limit
        ? "nearLimit"
        : null;
  return (
    <div className="max-w-56">
      <span className="text-app-ink">
        {amount(item.quota_type, item.current_value)}
      </span>
      {share === null ? null : <span> ({figures.percent(share)})</span>}
      {share === null ? null : (
        <div
          aria-hidden="true"
          className="bg-app-muted mt-1.5 h-1.5 overflow-hidden rounded-full"
        >
          <div
            className={clsx(
              "h-full rounded-full",
              item.over_hard_limit
                ? "bg-app-danger"
                : state
                  ? "bg-app-warning"
                  : "bg-app-accent",
            )}
            style={{ width: `${Math.min(100, share * 100)}%` }}
          />
        </div>
      )}
      {state ? (
        <p
          className={clsx(
            "mt-1",
            item.over_hard_limit ? "text-app-danger" : "text-app-warning",
          )}
        >
          {t(state)}
        </p>
      ) : null}
    </div>
  );
}
