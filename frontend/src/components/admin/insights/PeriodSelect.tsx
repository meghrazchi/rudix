"use client";

import { useTranslations } from "next-intl";

import { PERIODS, type Period } from "@/components/admin/insights/period";
import { Select } from "@/components/ui/Input";
import { useTabParam } from "@/components/ui/use-tab-param";

/** Period of the page, kept in the address (`?period=7d`). */
export function usePeriod(): [Period, (next: Period) => void] {
  return useTabParam(PERIODS, "period");
}

/** Links to another page of figures with the period of this one. */
export function usePeriodLink(): (path: string) => string {
  const [period] = usePeriod();
  return (path) => `${path}${path.includes("?") ? "&" : "?"}period=${period}`;
}

/** The one time filter of a page; it applies to everything below it. */
export function PeriodSelect({
  value,
  onChange,
}: {
  value: Period;
  onChange: (next: Period) => void;
}) {
  const t = useTranslations("adminOverview.period");
  return (
    <div className="w-40 shrink-0">
      <Select
        aria-label={t("label")}
        value={value}
        onChange={(event) => onChange(event.target.value as Period)}
      >
        {(["7d", "30d", "90d"] as const).map((period) => (
          <option key={period} value={period}>
            {t(period)}
          </option>
        ))}
      </Select>
    </div>
  );
}
