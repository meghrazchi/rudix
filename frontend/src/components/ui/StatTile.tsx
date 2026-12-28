import type { ReactNode } from "react";
import { ArrowDownRight, ArrowRight, ArrowUpRight } from "lucide-react";
import Link from "next/link";
import clsx from "clsx";
import { useTranslations } from "next-intl";

export type StatChange = {
  /** Already formatted, for example "+12%". */
  label: string;
  direction: "up" | "down" | "flat";
  /** Whether that direction is good news; omit when it is neither. */
  good?: boolean;
};

export type StatTileProps = {
  label: string;
  /** Formatted value. Null shows `emptyHint` instead of an invented number. */
  value: string | null;
  /** What would create the number, for example "Ask a first question". */
  emptyHint?: string;
  change?: StatChange;
  /** Recent values, oldest first. Decorative: the change says it in words. */
  trend?: readonly number[];
  /** Page behind the number. */
  href?: string;
  loading?: boolean;
  icon?: ReactNode;
  /** What the value is part of, for example "of 40 documents". */
  note?: string;
};

const CHANGE_ICON = {
  up: ArrowUpRight,
  down: ArrowDownRight,
  flat: ArrowRight,
} as const;

const SPARK_WIDTH = 72;
const SPARK_HEIGHT = 24;

/** SVG points of a sparkline; a flat series sits in the middle. */
export function sparklinePoints(values: readonly number[]): string {
  const min = Math.min(...values);
  const span = Math.max(...values) - min;
  const step = SPARK_WIDTH / (values.length - 1);
  return values
    .map((value, index) => {
      const ratio = span === 0 ? 0.5 : (value - min) / span;
      const y = SPARK_HEIGHT - 2 - ratio * (SPARK_HEIGHT - 4);
      return `${(index * step).toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

/** One key number with its change against the previous period. */
export function StatTile({
  label,
  value,
  emptyHint,
  change,
  trend,
  href,
  loading = false,
  icon,
  note,
}: StatTileProps) {
  const t = useTranslations("ui");
  const ChangeIcon = CHANGE_ICON[change?.direction ?? "flat"];
  const frame = clsx(
    "border-app-border bg-app-surface block min-h-[116px] rounded-lg border p-4",
    href && "app-focus hover:border-app-border-control transition-colors",
  );
  const body = (
    <>
      <p className="text-app-ink-muted flex items-center gap-2 text-sm">
        {icon}
        {label}
      </p>
      {loading ? (
        <span role="status" className="mt-3 block">
          <span
            aria-hidden="true"
            className="bg-app-muted block h-7 w-20 animate-pulse rounded"
          />
          <span className="sr-only">{t("loading")}</span>
        </span>
      ) : value === null ? (
        <>
          <p className="text-app-ink mt-2 text-base font-medium">
            {t("noDataYet")}
          </p>
          {emptyHint ? (
            <p className="text-app-ink-subtle mt-1 text-sm">{emptyHint}</p>
          ) : null}
        </>
      ) : (
        <>
          <div className="mt-1 flex items-end justify-between gap-3">
            <p className="text-app-ink text-[28px] leading-9 font-semibold">
              {value}
            </p>
            {trend && trend.length > 1 ? (
              <svg
                aria-hidden="true"
                viewBox={`0 0 ${SPARK_WIDTH} ${SPARK_HEIGHT}`}
                className="text-app-accent mb-1.5 h-6 w-[72px] shrink-0 overflow-visible"
              >
                <polyline
                  points={sparklinePoints(trend)}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            ) : null}
          </div>
          {note ? (
            <p className="text-app-ink-subtle mt-1 text-sm">{note}</p>
          ) : null}
          {change ? (
            <p
              className={clsx(
                "mt-1 flex min-w-0 items-center gap-1 text-sm whitespace-nowrap",
                change.good === undefined
                  ? "text-app-ink-subtle"
                  : change.good
                    ? "text-app-success"
                    : "text-app-danger",
              )}
            >
              <ChangeIcon aria-hidden="true" className="h-4 w-4 shrink-0" />
              {change.label}
              {/* One line in the narrowest tile: short words, in full on hover. */}
              <span
                aria-hidden="true"
                title={t("vsPreviousPeriod")}
                className="text-app-ink-subtle min-w-0 truncate text-xs"
              >
                {t("vsBefore")}
              </span>
              <span className="sr-only">{t("vsPreviousPeriod")}</span>
            </p>
          ) : null}
        </>
      )}
    </>
  );
  return href ? (
    <Link href={href} className={frame}>
      {body}
    </Link>
  ) : (
    <div className={frame}>{body}</div>
  );
}
