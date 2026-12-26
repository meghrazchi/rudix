/** Periods of every insights page; the first one is the default. */
export const PERIODS = ["30d", "7d", "90d"] as const;
export type Period = (typeof PERIODS)[number];

export type DateWindow = { from: string; to: string };

export type PeriodWindows = {
  days: number;
  current: DateWindow;
  /** The same number of days right before `current`. */
  previous: DateWindow;
};

const DAY_MS = 86_400_000;
const PERIOD_DAYS: Record<Period, number> = { "7d": 7, "30d": 30, "90d": 90 };

const isoDay = (ms: number) => new Date(ms).toISOString().slice(0, 10);

/** Whole UTC days ending today, and the same span before them. */
export function periodWindows(
  period: Period,
  now: Date = new Date(),
): PeriodWindows {
  const days = PERIOD_DAYS[period];
  const today = Date.UTC(
    now.getUTCFullYear(),
    now.getUTCMonth(),
    now.getUTCDate(),
  );
  const day = (offset: number) => isoDay(today - offset * DAY_MS);
  return {
    days,
    current: { from: day(days - 1), to: day(0) },
    previous: { from: day(2 * days - 1), to: day(days) },
  };
}

/** The same number of days right before a window. */
export function windowBefore({ from, to }: DateWindow): DateWindow {
  const start = Date.parse(`${from}T00:00:00Z`);
  const length = Date.parse(`${to}T00:00:00Z`) - start;
  return {
    from: isoDay(start - length - DAY_MS),
    to: isoDay(start - DAY_MS),
  };
}

/** Monday (UTC) of the week a day belongs to, as the backend groups weeks. */
export function weekStart(date: string): string {
  const ms = Date.parse(`${date}T00:00:00Z`);
  const sinceMonday = (new Date(ms).getUTCDay() + 6) % 7;
  return isoDay(ms - sinceMonday * DAY_MS);
}

/**
 * Start dates of every day or week in the window, oldest first. A week that
 * began before the window is left out: its few days would look like a drop.
 */
export function bucketStarts(
  { from, to }: DateWindow,
  unit: "day" | "week",
): string[] {
  const step = unit === "day" ? DAY_MS : 7 * DAY_MS;
  const starts: string[] = [];
  const end = Date.parse(`${to}T00:00:00Z`);
  let ms = Date.parse(`${from}T00:00:00Z`);
  if (unit === "week" && weekStart(from) !== from) {
    ms = Date.parse(`${weekStart(from)}T00:00:00Z`) + step;
  }
  for (; ms <= end; ms += step) {
    starts.push(isoDay(ms));
  }
  return starts;
}
