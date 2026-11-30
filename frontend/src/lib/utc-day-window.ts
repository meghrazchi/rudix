const DAY_MS = 86_400_000;

/**
 * The last `days` whole UTC days, ending today (UTC), as `YYYY-MM-DD` strings.
 *
 * Shifting a date in local time and then formatting it in UTC gives an extra day around
 * local midnight when the window crosses a daylight saving change; this stays in UTC.
 */
export function utcDayWindow(
  days: number,
  now: Date = new Date(),
): { from: string; to: string } {
  const today = Date.UTC(
    now.getUTCFullYear(),
    now.getUTCMonth(),
    now.getUTCDate(),
  );
  const fmt = (ms: number) => new Date(ms).toISOString().slice(0, 10);
  return { from: fmt(today - (days - 1) * DAY_MS), to: fmt(today) };
}
