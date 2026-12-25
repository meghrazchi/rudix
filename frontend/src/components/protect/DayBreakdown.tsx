"use client";

import dynamic from "next/dynamic";
import { useFormatter, useTranslations } from "next-intl";

import type { DaySeries, DayValues } from "@/components/protect/day-series";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";

// recharts loads with the first chart, not with the page.
const DayChart = dynamic(() => import("@/components/protect/DayChart"), {
  ssr: false,
  loading: () => <SkeletonBlock rows={6} className="h-60 w-full" />,
});

/** A chart per day with its legend and the same numbers as a table. */
export function DayBreakdown({
  days,
  series,
}: {
  days: DayValues[];
  series: DaySeries[];
}) {
  const t = useTranslations("protect.insights");
  const format = useFormatter();
  const formatDay = (day: string) =>
    format.dateTime(new Date(`${day}T00:00:00Z`), {
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    });
  const gaps = days.filter((item) => item.values === null).length;
  return (
    <div className="space-y-3">
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[#5f5b72]">
        {series.map((item) => (
          <li key={item.key} className="flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-sm"
              style={{ backgroundColor: item.color }}
            />
            {item.label}
          </li>
        ))}
      </ul>
      <div aria-hidden="true">
        <DayChart
          days={days}
          series={series}
          formatDay={formatDay}
          noDataLabel={t("noData")}
        />
      </div>
      {gaps > 0 ? (
        <p className="text-sm text-[#5f5b72]">{t("gaps", { count: gaps })}</p>
      ) : null}
      <details className="text-sm">
        <summary className="cursor-pointer font-semibold text-[#3e376f]">
          {t("showTable")}
        </summary>
        <div className="mt-2 max-h-72 overflow-auto" tabIndex={0}>
          <table className="w-full text-start text-sm">
            <thead>
              <tr>
                <th scope="col" className="p-1 text-start">
                  {t("day")}
                </th>
                {series.map((item) => (
                  <th key={item.key} scope="col" className="p-1 text-end">
                    {item.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {days.map(({ day, values }) => (
                <tr key={day} className="border-t border-[#ece9f7]">
                  <th scope="row" className="p-1 text-start font-normal">
                    {formatDay(day)}
                  </th>
                  {values ? (
                    series.map(({ key }) => (
                      <td key={key} className="p-1 text-end tabular-nums">
                        {format.number(values[key] ?? 0)}
                      </td>
                    ))
                  ) : (
                    <td
                      colSpan={series.length}
                      className="p-1 text-end text-[#5f5b72]"
                    >
                      {t("noData")}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
