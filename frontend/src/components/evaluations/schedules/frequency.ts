/** Simple schedules as cron text ("minute hour day month weekday") and back. */

export type Frequency = {
  kind: "daily" | "weekly" | "custom";
  /** "HH:MM" */
  time: string;
  /** 0 is Sunday. */
  weekday: number;
  cron: string;
};

const SIMPLE = /^(\d{1,2}) (\d{1,2}) \* \* (\*|[0-7])$/;
const START: Frequency = {
  kind: "daily",
  time: "03:00",
  weekday: 1,
  cron: "0 3 * * *",
};

const two = (value: string) => value.padStart(2, "0");

export function readFrequency(cron: string | undefined): Frequency {
  if (!cron) return START;
  const parts = SIMPLE.exec(cron.trim());
  if (!parts || Number(parts[1]) > 59 || Number(parts[2]) > 23) {
    return { ...START, kind: "custom", cron };
  }
  const [, minute, hour, day] = parts;
  return {
    kind: day === "*" ? "daily" : "weekly",
    time: `${two(hour)}:${two(minute)}`,
    weekday: day === "*" ? START.weekday : Number(day) % 7,
    cron,
  };
}

export function toCron({ kind, time, weekday, cron }: Frequency): string {
  if (kind === "custom") return cron.trim();
  const [hour, minute] = time.split(":").map(Number);
  return `${minute} ${hour} * * ${kind === "daily" ? "*" : weekday}`;
}
