import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AutomationSettingsRoutePage from "@/app/(app)/admin/ai/automations/page";
import en from "@/i18n/messages/en.json";
import {
  adminRow,
  adminSettings,
  automation,
  refusal,
} from "@/test/automations";
import { flags } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = createFakeApi();
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
  apiRequestVoid: (...args: Parameters<typeof api.request>) =>
    api.request(...args),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const texts = en.adminAutomations;
const SETTINGS = "/admin/automations/settings";
const show = () =>
  renderWithProviders(<AutomationSettingsRoutePage />, {
    session: testSession("admin"),
  });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const list = (items = [adminRow()], next: string | null = null) => ({
  items,
  next_cursor: next,
});

beforeEach(() => {
  api.reset();
  setAddress("/admin/ai/automations");
  api.reply({
    "/feature-flags": flags({ automations: true }),
    [SETTINGS]: adminSettings(),
    "/admin/automations": list(),
  });
});

describe("settings of automations", () => {
  it("leads to the features while it is off and asks nothing", async () => {
    api.reply({ "/feature-flags": flags() });
    show();
    expect(await screen.findByText(texts.off)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: texts.features })).toHaveAttribute(
      "href",
      "/admin/organization/features",
    );
    expect(api.callsTo(SETTINGS)).toHaveLength(0);
  });

  it("shows the month and turns things on and off", async () => {
    api.reply({
      [`PUT ${SETTINGS}`]: (call: { json: object }) => adminSettings(call.json),
    });
    show();
    expect(await screen.findByText("$1.50")).toBeInTheDocument();
    expect(screen.getByText("of $20.00")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: texts.email }));
    expect(await screen.findByText(texts.saved)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: texts.enabled }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("switch", { name: texts.enabled }));
    press(texts.turnOff);
    await waitFor(() =>
      expect(
        screen.getByRole("switch", { name: texts.enabled }),
      ).not.toBeChecked(),
    );
    fireEvent.click(screen.getByRole("switch", { name: texts.enabled }));
    await waitFor(() =>
      expect(api.callsTo(SETTINGS, "PUT").map((call) => call.json)).toEqual([
        { email_allowed: false },
        { enabled: false },
        { enabled: true },
      ]),
    );
  });

  it("changes the budget and goes back to the default", async () => {
    api.reply({
      [SETTINGS]: adminSettings({ budget_is_default: false }),
      [`PUT ${SETTINGS}`]: (call: { json: { monthly_budget_usd?: number } }) =>
        call.json.monthly_budget_usd === undefined
          ? adminSettings({ monthly_budget_usd: 5 })
          : adminSettings({
              monthly_budget_usd: call.json.monthly_budget_usd,
              budget_is_default: false,
            }),
    });
    show();
    const budget = await screen.findByLabelText(texts.budget);
    const save = screen.getByRole("button", { name: texts.save });
    expect(save).toBeDisabled();
    fireEvent.change(budget, { target: { value: "-1" } });
    expect(save).toBeDisabled();
    // Enter in the field must not send it either.
    fireEvent.submit(budget.closest("form")!);
    fireEvent.change(budget, { target: { value: "20" } });
    fireEvent.submit(budget.closest("form")!);
    expect(api.callsTo(SETTINGS, "PUT")).toHaveLength(0);
    fireEvent.change(budget, { target: { value: "35" } });
    fireEvent.click(save);
    expect(await screen.findByText("of $35.00")).toBeInTheDocument();
    press(texts.useDefault);
    await waitFor(() => expect(budget).toHaveValue(5));
    expect(screen.getByText(texts.budgetDefault)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: texts.useDefault })).toBeNull();
  });

  it("says when the budget is used up, and that a save failed", async () => {
    api.reply({
      [SETTINGS]: adminSettings({
        used_this_month_usd: 20,
        results_this_month: 0,
      }),
      [`PUT ${SETTINGS}`]: refusal("rate_limited"),
    });
    show();
    expect(await screen.findByText(texts.reached)).toBeInTheDocument();
    expect(screen.getByText(texts.resultsHint)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: texts.email }));
    expect(
      await screen.findByText(en.automations.errors.rate_limited),
    ).toBeInTheDocument();
  });

  it("says when the operator stopped everything, and repeats a failed load", async () => {
    api.reply({ [SETTINGS]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ [SETTINGS]: adminSettings({ switch: "paused_by_operator" }) });
    fireEvent.click(retry);
    expect(await screen.findByText(texts.operator)).toBeInTheDocument();
  });
});

describe("automations of all people", () => {
  it("shows names, owners and cost, and pauses one after asking", async () => {
    api.reply({
      "/admin/automations": list([
        adminRow({ last_outcome: null }),
        adminRow({
          id: "a2",
          name: "Other",
          recipe_key: "newer",
          status: "paused",
          pause_reason: "failing",
        }),
      ]),
      "POST /admin/automations/a1/pause": refusal("rate_limited"),
    });
    show();
    const table = await screen.findByRole("table");
    await within(table).findByText("What changed");
    expect(within(table).getAllByText("Mina")).toHaveLength(2);
    expect(within(table).getAllByText("$0.50")).toHaveLength(2);
    expect(within(table).getByText("newer")).toBeInTheDocument();
    expect(within(table).getByText("Needs attention")).toBeInTheDocument();
    fireEvent.click(within(table).getByRole("button", { name: texts.pause }));
    const ask = await screen.findByRole("dialog");
    fireEvent.click(within(ask).getByRole("button", { name: texts.pause }));
    expect(
      await screen.findByText(en.automations.errors.rate_limited),
    ).toBeInTheDocument();
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    api.reply({ "POST /admin/automations/a1/pause": undefined });
    fireEvent.click(within(table).getByRole("button", { name: texts.pause }));
    fireEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: texts.pause,
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText(/is yours now/)).toBeNull();
  });

  it.each([
    { owner_id: null, owner_name: null, pause_reason: null },
    { pause_reason: "owner_left" },
    { pause_reason: "owner_not_allowed" },
  ])("takes over one whose owner is gone", async (patch) => {
    api.reply({
      "/admin/automations": list([adminRow({ status: "paused", ...patch })]),
      "POST /admin/automations/a1/take-over": automation({ status: "paused" }),
    });
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: texts.takeOver }),
    );
    fireEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: texts.takeOver,
      }),
    );
    expect(await screen.findByText(/is yours now/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: texts.openTaken })).toHaveAttribute(
      "href",
      "/automations?automation=a1",
    );
    press("Dismiss");
    expect(screen.queryByText(/is yours now/)).toBeNull();
  });

  it("filters in the address and loads more", async () => {
    api.reply({
      "/admin/automations": (call: { query: { cursor?: string } }) =>
        call.query.cursor
          ? list([adminRow({ id: "a2", name: "Second" })])
          : list([adminRow()], "next"),
    });
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: /load more|show more/i }),
    );
    expect(await screen.findByText("Second")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "attention" },
    });
    expect(currentAddress()).toBe("/admin/ai/automations?show=attention");
    await waitFor(() =>
      expect(
        api
          .callsTo("/admin/automations")
          .some((call) => call.query.needs_attention === "true"),
      ).toBe(true),
    );
  });

  it("repeats a failed load", async () => {
    api.reply({ "/admin/automations": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/admin/automations": list([]) });
    fireEvent.click(retry);
    expect(await screen.findByText(texts.emptyTitle)).toBeInTheDocument();
  });
});
