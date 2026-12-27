import { z } from "zod";

import {
  browserZone,
  type RecipeKey,
} from "@/components/automations/shared/recipes";
import type {
  Automation,
  AutomationOptions,
  AutomationSchedule,
  AutomationScope,
} from "@/lib/api/automations";

export const LANGUAGES = [
  "auto",
  "same_as_question",
  "workspace_default",
  "en",
  "de",
  "es",
  "fr",
] as const;
export const DATE_KINDS = ["expiry", "review", "field"] as const;
export const PLACES = [
  "all",
  "collections",
  "connections",
  "documents",
] as const;
export type PlaceMode = (typeof PLACES)[number];

/** What the card opens with. */
export type CardStart = {
  recipe: RecipeKey;
  name: string;
  settings: Record<string, unknown>;
  schedule: AutomationSchedule;
  /** What was not understood in the sentence. */
  notes: readonly string[];
  /** The answer in the chat already shows what the first result looks like. */
  based?: boolean;
  /** Set to change one that exists. */
  automation?: Automation;
};

const KINDS = [
  "daily",
  "weekdays",
  "weekly",
  "monthly",
  "monthly_first",
  "on_change",
  "manual",
] as const;
const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;
/** The server refuses a topic without a word, such as "--". */
const WORD = /[\p{L}\p{N}]/u;

const within = (text: string, min: number, max: number) =>
  text.trim() !== "" && Number(text) >= min && Number(text) <= max;

const isDay = (text: string) =>
  within(text, 1, 28) && Number.isInteger(Number(text));

/** The last moment of a chosen day in the time of this browser. */
const endOfDay = (day: string) => new Date(`${day}T23:59:59`);

/** `YYYY-MM-DD` of a stored end in the time of this browser. */
export function dayOf(moment: string | null | undefined): string {
  if (!moment) return "";
  const date = new Date(moment);
  const two = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

export const cardSchema = z
  .object({
    recipe: z.custom<RecipeKey>(),
    question: z.string().trim().max(2000, "question"),
    topic: z.string().trim().max(200, "topic"),
    days: z.string(),
    dates: z.array(z.enum(DATE_KINDS)),
    kind: z.enum(KINDS),
    time: z.string(),
    weekday: z.string(),
    day: z.string(),
    atMost: z.enum(["hourly", "daily", "weekly"]),
    timezone: z.string(),
    mode: z.enum(PLACES),
    ids: z.array(z.string()),
    name: z.string().trim().min(1, "name").max(120, "name"),
    email: z.boolean(),
    empty: z.boolean(),
    language: z.enum(LANGUAGES),
    ends: z.string(),
    maxCost: z.string(),
  })
  .superRefine((form, context) => {
    const refuse = (path: string) =>
      context.addIssue({ code: "custom", path: [path], message: path });
    const { recipe, kind } = form;
    if (recipe === "repeat_question" && form.question.length < 3) {
      refuse("question");
    }
    if (
      recipe === "topic_watch" &&
      (form.topic.length < 2 || !WORD.test(form.topic))
    ) {
      refuse("topic");
    }
    if (recipe === "dates_ahead" && form.dates.length === 0) refuse("dates");
    if (kind !== "manual" && kind !== "on_change" && !CLOCK.test(form.time)) {
      refuse("time");
    }
    if (kind === "monthly" && !isDay(form.day)) {
      refuse("day");
    }
    if (form.mode !== "all" && form.ids.length === 0) {
      context.addIssue({ code: "custom", path: ["ids"], message: "place" });
    }
    if (form.ends && endOfDay(form.ends).getTime() < Date.now()) {
      refuse("ends");
    }
    if (form.maxCost.trim() && !within(form.maxCost, 0.01, 100)) {
      refuse("maxCost");
    }
  });

export type CardForm = z.infer<typeof cardSchema>;

/** Fields behind "More options": an error there has to open them. */
export const ADVANCED = ["name", "dates", "ends", "maxCost"] as const;

/** Days before a date that the card offers. */
export const DAYS = [7, 14, 30, 60, 90];

export function readStart(start: CardStart): CardForm {
  const { recipe, settings, schedule, automation } = start;
  const options = automation?.options;
  const scope = (settings.scope ?? { mode: "all" }) as AutomationScope;
  return {
    recipe,
    question: String(settings.question ?? ""),
    topic: String(settings.topic ?? ""),
    days: String(settings.days ?? 30),
    dates: (settings.dates as CardForm["dates"] | undefined) ?? [...DATE_KINDS],
    kind: schedule.kind,
    time: schedule.time,
    weekday: schedule.weekday ?? "monday",
    day: String(schedule.day ?? 1),
    atMost: schedule.at_most,
    timezone: schedule.timezone || browserZone(),
    mode: scope.mode,
    ids:
      scope.mode === "all" ? [] : (scope[`${singular(scope.mode)}_ids`] ?? []),
    name: start.name,
    email: options?.email ?? false,
    empty: options?.notify_when_empty ?? false,
    language: options?.answer_language ?? "auto",
    ends: dayOf(options?.ends_at),
    maxCost: options?.max_cost_usd ? String(options.max_cost_usd) : "",
  };
}

const singular = (mode: Exclude<PlaceMode, "all">) =>
  mode.slice(0, -1) as "collection" | "connection" | "document";

export function toSettings(form: CardForm): Record<string, unknown> {
  const scope =
    form.mode === "all"
      ? { mode: "all" }
      : { mode: form.mode, [`${singular(form.mode)}_ids`]: form.ids };
  switch (form.recipe) {
    case "repeat_question":
      return { scope, question: form.question };
    case "topic_watch":
      return { scope, topic: form.topic };
    case "dates_ahead":
      return { scope, days: Number(form.days), dates: form.dates };
    default:
      return { scope };
  }
}

/** Only the values this kind of plan uses. */
export function toSchedule(form: CardForm): AutomationSchedule {
  const { kind, atMost, timezone } = form;
  const weekly = kind === "weekly" || kind === "monthly_first";
  return {
    kind,
    // An unfinished value must not break the sentence below the fields.
    time: CLOCK.test(form.time) ? form.time : "08:00",
    at_most: atMost,
    timezone,
    weekday: weekly
      ? (form.weekday as NonNullable<AutomationSchedule["weekday"]>)
      : null,
    day: kind === "monthly" ? Number(isDay(form.day) ? form.day : 1) : null,
  };
}

export function toOptions(
  form: CardForm,
  automation?: Automation,
): AutomationOptions {
  const stored = automation?.options.ends_at ?? null;
  return {
    email: form.email,
    notify_when_empty: form.empty,
    answer_language: form.language,
    // The stored time stays exact while the day is the same.
    ends_at: !form.ends
      ? null
      : form.ends === dayOf(stored)
        ? stored
        : endOfDay(form.ends).toISOString(),
    max_cost_usd: form.maxCost.trim() ? Number(form.maxCost) : null,
  };
}

/** A preview belongs to these values; with others it has to be made again. */
export const previewKey = (form: CardForm): string =>
  JSON.stringify([toSettings(form), form.language]);
