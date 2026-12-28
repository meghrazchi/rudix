import { describe, expect, it } from "vitest";

import {
  cardSchema,
  dayOf,
  previewKey,
  readStart,
  toOptions,
  toSchedule,
  toSettings,
  type CardForm,
  type CardStart,
} from "@/components/automations/card/card-schema";
import { automation, plan, ZONE } from "@/test/automations";

const start = (patch: Partial<CardStart> = {}): CardStart => ({
  recipe: "weekly_changes",
  name: "What changed",
  settings: {},
  schedule: plan(),
  notes: [],
  ...patch,
});
const form = (patch: Partial<CardForm> = {}): CardForm => ({
  ...readStart(start()),
  ...patch,
});
const problems = (patch: Partial<CardForm>) =>
  cardSchema
    .safeParse(form(patch))
    .error?.issues.map((issue) => issue.message) ?? [];

describe("the card of an automation", () => {
  it("fills in what was not said", () => {
    expect(readStart(start())).toMatchObject({
      question: "",
      topic: "",
      days: "30",
      dates: ["expiry", "review", "field"],
      weekday: "monday",
      day: "1",
      mode: "all",
      ids: [],
      email: false,
      language: "auto",
      ends: "",
      maxCost: "",
    });
    expect(
      readStart(
        start({ schedule: plan({ weekday: null, day: 5, timezone: "" }) }),
      ),
    ).toMatchObject({ weekday: "monday", day: "5", timezone: ZONE });
  });

  it("reads a stored automation back", () => {
    const stored = automation({
      settings: {
        scope: { mode: "collections", collection_ids: ["k1"] },
        topic: "Acme",
      },
      options: {
        email: true,
        notify_when_empty: true,
        answer_language: "de",
        ends_at: "2030-01-31T12:00:00Z",
        max_cost_usd: 0.5,
      },
    });
    const read = readStart(
      start({
        recipe: "topic_watch",
        settings: stored.settings,
        automation: stored,
      }),
    );
    expect(read).toMatchObject({
      topic: "Acme",
      mode: "collections",
      ids: ["k1"],
      email: true,
      empty: true,
      language: "de",
      ends: "2030-01-31",
      maxCost: "0.5",
    });
    // The exact time stays while the day is the same.
    expect(toOptions(read, stored).ends_at).toBe("2030-01-31T12:00:00Z");
    expect(toOptions({ ...read, ends: "2030-02-01" }, stored).ends_at).toBe(
      new Date("2030-02-01T23:59:59").toISOString(),
    );
    expect(toOptions({ ...read, ends: "", maxCost: " " })).toMatchObject({
      ends_at: null,
      max_cost_usd: null,
    });
    // A place whose IDs are missing is an empty choice, not a crash.
    expect(
      readStart(start({ settings: { scope: { mode: "documents" } } })).ids,
    ).toEqual([]);
  });

  it("sends only the settings of its kind", () => {
    const place = { mode: "documents" as const, ids: ["d1"] };
    const scope = { mode: "documents", document_ids: ["d1"] };
    expect(toSettings(form(place))).toEqual({ scope });
    expect(
      toSettings(form({ ...place, recipe: "repeat_question", question: "Q?" })),
    ).toEqual({ scope, question: "Q?" });
    expect(toSettings(form({ recipe: "topic_watch", topic: "Acme" }))).toEqual({
      scope: { mode: "all" },
      topic: "Acme",
    });
    expect(
      toSettings(form({ recipe: "dates_ahead", dates: ["expiry"] })),
    ).toEqual({ scope: { mode: "all" }, days: 30, dates: ["expiry"] });
    expect(previewKey(form())).not.toBe(previewKey(form({ language: "fr" })));
    expect(previewKey(form())).toBe(previewKey(form({ kind: "daily" })));
  });

  it("sends only the values of its plan", () => {
    expect(toSchedule(form({ kind: "daily" }))).toMatchObject({
      kind: "daily",
      weekday: null,
      day: null,
    });
    expect(toSchedule(form({ kind: "monthly_first" })).weekday).toBe("monday");
    expect(toSchedule(form({ kind: "monthly", day: "28" })).day).toBe(28);
    // Half-typed values keep the sentence readable; the form refuses them.
    expect(
      toSchedule(form({ kind: "monthly", day: "99", time: "" })),
    ).toMatchObject({ day: 1, time: "08:00" });
  });

  it("refuses what the server would refuse", () => {
    expect(problems({})).toEqual([]);
    expect(problems({ recipe: "repeat_question", question: "a" })).toEqual([
      "question",
    ]);
    expect(problems({ recipe: "topic_watch", topic: "" })).toEqual(["topic"]);
    expect(problems({ recipe: "topic_watch", topic: "--" })).toEqual(["topic"]);
    expect(problems({ recipe: "dates_ahead", dates: [] })).toEqual(["dates"]);
    expect(problems({ time: "" })).toEqual(["time"]);
    expect(problems({ time: "", kind: "manual" })).toEqual([]);
    expect(problems({ time: "", kind: "on_change" })).toEqual([]);
    for (const day of ["", "0", "29", "2.5"]) {
      expect(problems({ kind: "monthly", day })).toEqual(["day"]);
    }
    expect(problems({ kind: "monthly", day: "28" })).toEqual([]);
    expect(problems({ mode: "documents" })).toEqual(["place"]);
    expect(problems({ ends: "2020-01-01" })).toEqual(["ends"]);
    expect(problems({ ends: "2999-01-01" })).toEqual([]);
    expect(problems({ maxCost: "0" })).toEqual(["maxCost"]);
    expect(problems({ maxCost: "100" })).toEqual([]);
    expect(problems({ name: " " })).toEqual(["name"]);
  });

  it("reads the day of a stored end", () => {
    expect(dayOf(null)).toBe("");
    expect(dayOf(new Date(2030, 0, 5, 12).toISOString())).toBe("2030-01-05");
  });
});
