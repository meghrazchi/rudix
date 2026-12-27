import { renderHook } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it } from "vitest";

import { recipeOf } from "@/components/automations/shared/recipes";
import {
  errorDetail,
  useErrorText,
} from "@/components/automations/shared/use-error-text";
import {
  useNextText,
  useScheduleText,
} from "@/components/automations/shared/use-schedule-text";
import {
  useOutcomeText,
  useStateText,
} from "@/components/automations/shared/use-state-text";
import { useCountsText } from "@/components/automations/results/use-counts-text";
import en from "@/i18n/messages/en.json";
import { automation, plan, refusal, resultRow } from "@/test/automations";

const texts = en.automations;

function read<Value>(hook: () => Value): Value {
  return renderHook(hook, {
    wrapper: ({ children }) => (
      <NextIntlClientProvider locale="en" messages={en}>
        {children}
      </NextIntlClientProvider>
    ),
  }).result.current;
}
const clean = (text: string) => text.replaceAll(/\s/g, " ");

describe("words of the automation pages", () => {
  it("says when an automation runs, with the zone only when it differs", () => {
    const say = read(useScheduleText);
    const time = "08:30";
    expect(clean(say(plan({ kind: "daily", time })))).toBe(
      "Every day at 8:30 AM",
    );
    expect(clean(say(plan({ kind: "weekdays", time })))).toBe(
      "Monday to Friday at 8:30 AM",
    );
    expect(clean(say(plan({ weekday: "sunday" })))).toBe(
      "Every Sunday at 8:00 AM",
    );
    expect(clean(say(plan({ kind: "monthly", weekday: null, day: 5 })))).toBe(
      "On day 5 of each month at 8:00 AM",
    );
    expect(clean(say(plan({ kind: "monthly_first" })))).toBe(
      "The first Monday of each month at 8:00 AM",
    );
    expect(clean(say(plan({ kind: "daily", timezone: "Asia/Tehran" })))).toBe(
      "Every day at 8:00 AM (Asia/Tehran)",
    );
    expect(say(plan({ kind: "manual" }))).toBe(texts.when.manual);
    expect(say(plan({ kind: "on_change", at_most: "weekly" }))).toBe(
      texts.when.on_change.weekly,
    );
  });

  it("says when the next result comes", () => {
    const say = read(useNextText);
    expect(say(automation())).toMatch(/December/);
    expect(say(automation({ status: "paused" }))).toBe(texts.next.paused);
    expect(say(automation({ schedule: plan({ kind: "on_change" }) }))).toBe(
      texts.next.on_change,
    );
    expect(say(automation({ next_run_at: null }))).toBe(texts.next.manual);
  });

  it("marks only states that need somebody", () => {
    const say = read(useStateText);
    const state = (patch: Parameters<typeof automation>[0]) =>
      say(automation(patch));
    expect(state({})).toEqual({ label: "On", tone: "neutral" });
    expect(state({ last_outcome: null }).label).toBe("On");
    expect(state({ unused: true }).label).toBe(texts.state.unread);
    expect(state({ last_outcome: "budget_reached" })).toEqual({
      label: texts.state.attention,
      tone: "warning",
    });
    const paused = (reason: string | null) =>
      state({ status: "paused", pause_reason: reason });
    expect(paused("paused_by_user").label).toBe("Paused");
    expect(paused("ended").label).toBe("Ended");
    expect(paused("owner_left").tone).toBe("warning");
  });

  it("explains reasons and outcomes, also unknown ones", () => {
    const say = read(useOutcomeText);
    expect(say("source_removed")).toBe(texts.reason.source_removed);
    expect(say("quota_reached")).toBe(texts.outcome.quota_reached);
    expect(say("something_new")).toBe(texts.outcome.failed);
  });

  it("explains refusals of the server", () => {
    const say = read(useErrorText);
    expect(say(null)).toBeNull();
    expect(
      say(refusal("automation_limit_reached", { limit: 10, scope: "person" })),
    ).toContain("You have 10");
    expect(
      say(
        refusal("automation_limit_reached", {
          limit: 200,
          scope: "organization",
        }),
      ),
    ).toContain("limit of 200");
    expect(say(refusal("revision_conflict"))).toBe(
      texts.errors.revision_conflict,
    );
    expect(say(refusal("odd"))).toBe("Refused: odd");
    expect(errorDetail(new Error("x"), "limit")).toBeUndefined();
    expect(errorDetail(refusal("x"), "limit")).toBeUndefined();
  });

  it("sums up a result in one line", () => {
    const say = read(useCountsText);
    const line = (recipe: string, counts: Record<string, number>) =>
      say(
        resultRow({
          counts,
          automation: { id: "a", name: "n", recipe_key: recipe },
        }),
      );
    expect(line("weekly_changes", { new: 2, changed: 1, removed: 0 })).toBe(
      "2 new documents, 1 changed",
    );
    expect(line("repeat_question", { answers: 1 })).toBe("New answer");
    expect(line("repeat_question", { answers: 0 })).toBe(texts.counts.noAnswer);
    expect(line("topic_watch", {})).toBe(texts.counts.some);
    expect(line("newer_recipe", { x: 1 })).toBe(texts.counts.some);
    expect(say(resultRow({ kind: "nothing_new" }))).toBe(texts.counts.nothing);
  });

  it("knows its own recipes only", () => {
    expect(recipeOf("dates_ahead")).toBe("dates_ahead");
    expect(recipeOf("newer_recipe")).toBeNull();
  });
});
