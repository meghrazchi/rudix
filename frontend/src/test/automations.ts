import type {
  AdminAutomation,
  AdminAutomationSettings,
  Automation,
  AutomationResult,
  AutomationResultSummary,
  AutomationRun,
  AutomationSchedule,
} from "@/lib/api/automations";
import { ApiClientError } from "@/lib/api/errors";

/** Records of the automation routes with only what a test cares about. */

export const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;
const WHEN = "2026-12-20T08:00:00Z";

export function refusal(
  code: string,
  details: Record<string, unknown> | null = null,
  status = 409,
): ApiClientError {
  return new ApiClientError({
    status,
    code: code as never,
    message: code,
    details,
    requestId: null,
    userMessage: `Refused: ${code}`,
    actionMessage: null,
    retryable: false,
  });
}

export function plan(
  patch: Partial<AutomationSchedule> = {},
): AutomationSchedule {
  return {
    kind: "weekly",
    time: "08:00",
    weekday: "monday",
    day: null,
    at_most: "daily",
    timezone: ZONE,
    ...patch,
  };
}

export function automation(patch: Partial<Automation> = {}): Automation {
  return {
    id: "a1",
    name: "News of the week",
    recipe_key: "weekly_changes",
    settings: { scope: { mode: "all" } },
    schedule: plan(),
    options: {
      email: false,
      notify_when_empty: false,
      answer_language: "auto",
      ends_at: null,
      max_cost_usd: null,
    },
    status: "active",
    pause_reason: null,
    next_run_at: "2026-12-28T07:00:00Z",
    last_run_at: WHEN,
    last_news_at: WHEN,
    last_outcome: "news",
    revision: 3,
    created_at: WHEN,
    unused: false,
    ...patch,
  };
}

export const automationList = (
  items: Automation[] = [automation()],
  state = "on",
) => ({ items, limits: { active: items.length, maximum: 10 }, switch: state });

export function resultRow(
  patch: Partial<AutomationResultSummary> = {},
): AutomationResultSummary {
  return {
    id: "r1",
    automation: {
      id: "a1",
      name: "News of the week",
      recipe_key: "weekly_changes",
    },
    kind: "news",
    created_at: WHEN,
    late: false,
    counts: { new: 2, changed: 1 },
    read: true,
    ...patch,
  };
}

export const resultList = (
  items: AutomationResultSummary[] = [],
  next: string | null = null,
) => ({
  items,
  next_cursor: next,
  unread: items.filter((item) => !item.read).length,
});

export function result(
  patch: Partial<AutomationResult> = {},
): AutomationResult {
  return {
    ...resultRow(),
    parts: [],
    rating: null,
    can: { rate: true, follow_up: true, edit: true },
    ...patch,
  };
}

export function run(patch: Partial<AutomationRun> = {}): AutomationRun {
  return {
    id: "run-1",
    automation_id: "a1",
    kind: "preview",
    status: "finished",
    outcome: "news",
    retry_at: null,
    result_id: "r1",
    ...patch,
  };
}

const TIMED = ["daily", "weekdays", "weekly", "monthly", "monthly_first"];
const recipe = (
  key: string,
  schedule: AutomationSchedule,
  settings: Record<string, unknown> = {},
  cost = "none",
) => ({
  recipe_key: key,
  schedules:
    schedule.kind === "on_change"
      ? ["on_change", "daily", "weekdays", "weekly", "manual"]
      : [...TIMED, "manual"],
  default_schedule: { ...schedule, timezone: "UTC" },
  default_settings: { scope: { mode: "all" }, ...settings },
  required: [],
  cost,
});

export const gallery = () => ({
  switch: "on",
  items: [
    recipe("weekly_changes", plan(), {}, "low"),
    recipe(
      "topic_watch",
      plan({ kind: "on_change", weekday: null }),
      {},
      "low",
    ),
    recipe("dates_ahead", plan(), {
      days: 30,
      dates: ["expiry", "review", "field"],
    }),
    recipe("repeat_question", plan(), {}, "low"),
    recipe("source_problems", plan({ kind: "on_change", weekday: null })),
  ],
});

export const connection = (id: string, name: string) => ({
  id,
  display_name: name,
  provider: { key: "confluence", display_name: "Confluence" },
});

export function adminRow(
  patch: Partial<AdminAutomation> = {},
): AdminAutomation {
  return {
    id: "a1",
    name: "News of the week",
    recipe_key: "weekly_changes",
    owner_id: "u2",
    owner_name: "Mina",
    status: "active",
    pause_reason: null,
    last_run_at: WHEN,
    last_outcome: "news",
    runs_this_month: 4,
    cost_this_month_usd: 0.5,
    ...patch,
  };
}

export function adminSettings(
  patch: Partial<AdminAutomationSettings> = {},
): AdminAutomationSettings {
  return {
    enabled: true,
    email_allowed: true,
    monthly_budget_usd: 20,
    budget_is_default: true,
    used_this_month_usd: 1.5,
    results_this_month: 12,
    switch: "on",
    ...patch,
  };
}
