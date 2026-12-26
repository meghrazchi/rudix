"use client";

import { useMemo } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { StatChange } from "@/components/ui/StatTile";

/** Numbers, money, shares and short days in the language of the page. */
export function useFigures() {
  const locale = useLocale();
  const t = useTranslations("adminOverview.change");
  return useMemo(() => {
    const format = (options: Intl.NumberFormatOptions) => {
      const formatter = new Intl.NumberFormat(locale, options);
      return (value: number) => formatter.format(value);
    };
    const day = new Intl.DateTimeFormat(locale, {
      day: "numeric",
      month: "short",
      timeZone: "UTC",
    });
    const seconds = format({
      style: "unit",
      unit: "second",
      unitDisplay: "short",
      maximumFractionDigits: 1,
    });
    const signedPercent = format({
      style: "percent",
      maximumFractionDigits: 0,
      signDisplay: "exceptZero",
    });
    const signedPoints = format({
      maximumFractionDigits: 0,
      signDisplay: "exceptZero",
    });

    function change(
      delta: number,
      label: string,
      good?: "up" | "down",
    ): StatChange {
      const direction = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
      return {
        label: direction === "flat" ? t("none") : label,
        direction,
        good:
          good === undefined || direction === "flat"
            ? undefined
            : direction === good,
      };
    }

    return {
      number: format({ maximumFractionDigits: 0 }),
      compact: format({ notation: "compact", maximumFractionDigits: 1 }),
      percent: format({ style: "percent", maximumFractionDigits: 0 }),
      /** Shares where a tenth of a percent matters, such as failures. */
      finePercent: format({ style: "percent", maximumFractionDigits: 1 }),
      money: format({
        style: "currency",
        currency: "USD",
        currencyDisplay: "narrowSymbol",
      }),
      /** Small amounts, such as the cost of one question. */
      fineMoney: format({
        style: "currency",
        currency: "USD",
        currencyDisplay: "narrowSymbol",
        maximumFractionDigits: 4,
      }),
      /** Milliseconds as seconds. */
      seconds: (ms: number) => seconds(ms / 1000),
      /** `YYYY-MM-DD` as a short day. */
      day: (date: string) => day.format(new Date(`${date}T00:00:00Z`)),
      /** Growth in percent; nothing to compare with when it started at zero. */
      growth: (
        value: number | null,
        previous: number | null,
        good?: "up" | "down",
      ): StatChange | undefined => {
        if (value === null || !previous) return undefined;
        const ratio = Math.round((value / previous - 1) * 100) / 100;
        return change(ratio, signedPercent(ratio), good);
      },
      /** Difference of two shares in percentage points. */
      points: (
        value: number | null,
        previous: number | null,
        good?: "up" | "down",
      ): StatChange | undefined => {
        if (value === null || previous === null) return undefined;
        const points = Math.round((value - previous) * 100);
        return change(
          points,
          t("points", { value: signedPoints(points) }),
          good,
        );
      },
    };
  }, [locale, t]);
}

export type Figures = ReturnType<typeof useFigures>;
