"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  periodWindows,
  windowBefore,
  type DateWindow,
  type Period,
} from "@/components/admin/insights/period";
import { usePeriod } from "@/components/admin/insights/PeriodSelect";
import { Input, Select } from "@/components/ui/Input";

export type DateWindowState = {
  window: DateWindow;
  previous: DateWindow;
  period: Period;
  custom: DateWindow | null;
  setPeriod: (period: Period) => void;
  setCustom: (window: DateWindow) => void;
};

/** A fixed period from the address, or own dates. */
export function useDateWindow(): DateWindowState {
  const [period, choosePeriod] = usePeriod();
  const [custom, setCustom] = useState<DateWindow | null>(null);
  const { current, previous } = periodWindows(period);
  return {
    window: custom ?? current,
    previous: custom ? windowBefore(custom) : previous,
    period,
    custom,
    setPeriod: (next) => {
      setCustom(null);
      choosePeriod(next);
    },
    setCustom,
  };
}

/** The time filter of a page that also takes own dates. */
export function DateWindowSelect({ state }: { state: DateWindowState }) {
  const t = useTranslations("adminOverview.period");
  const { window, custom, period, setPeriod, setCustom } = state;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="w-40 shrink-0">
        <Select
          aria-label={t("label")}
          value={custom ? "custom" : period}
          onChange={(event) =>
            event.target.value === "custom"
              ? setCustom(window)
              : setPeriod(event.target.value as Period)
          }
        >
          {(["7d", "30d", "90d", "custom"] as const).map((option) => (
            <option key={option} value={option}>
              {t(option)}
            </option>
          ))}
        </Select>
      </div>
      {custom
        ? (["from", "to"] as const).map((edge) => (
            <div key={edge} className="w-40 shrink-0">
              <Input
                type="date"
                aria-label={t(edge)}
                value={custom[edge]}
                min={edge === "to" ? custom.from : undefined}
                max={edge === "from" ? custom.to : undefined}
                onChange={(event) => {
                  // An unfinished date is empty and keeps the last one.
                  if (event.target.value) {
                    setCustom({ ...custom, [edge]: event.target.value });
                  }
                }}
              />
            </div>
          ))
        : null}
    </div>
  );
}
