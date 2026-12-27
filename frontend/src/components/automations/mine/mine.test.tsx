import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AutomationDrawer } from "@/components/automations/mine/AutomationDrawer";
import { MineTab } from "@/components/automations/mine/MineTab";
import en from "@/i18n/messages/en.json";
import type { AppRole } from "@/lib/auth-session";
import {
  automation,
  automationList,
  connection,
  gallery,
  refusal,
  resultList,
  resultRow,
  run,
} from "@/test/automations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = createFakeApi();
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
}));

const texts = en.automations;
const actions = {
  onOpen: vi.fn(),
  onEdit: vi.fn(),
  onDelete: vi.fn(),
  onClose: vi.fn(),
  onMissing: vi.fn(),
  onOpenResult: vi.fn(),
};
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  api.reset();
  Object.values(actions).forEach((action) => action.mockReset());
  api.reply({
    "/automations": automationList(),
    "/automations/gallery": gallery(),
    "/automations/results": resultList(),
  });
});

describe("the list of own automations", () => {
  const show = (role: AppRole = "member") =>
    renderWithProviders(<MineTab {...actions} />, {
      session: testSession(role),
    });

  it("shows when each runs, and opens, changes or deletes one", async () => {
    api.reply({
      "/automations": automationList([automation({ last_news_at: null })]),
    });
    show();
    expect(await screen.findByText(/Every Monday at/)).toBeInTheDocument();
    expect(screen.getByText("Not yet")).toBeInTheDocument();
    expect(screen.getByText("1 of 10 active")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "News of the week" }));
    expect(actions.onOpen).toHaveBeenCalledWith("a1");
    await chooseRowAction(texts.detail.edit);
    expect(actions.onEdit.mock.calls[0][0].id).toBe("a1");
    await chooseRowAction(texts.detail.delete);
    expect(actions.onDelete.mock.calls[0][0].id).toBe("a1");
  });

  it("pauses one, and says when that is refused", async () => {
    api.reply({
      "POST /automations/a1/pause": automation({ status: "paused" }),
    });
    show();
    await chooseRowAction(texts.detail.pause);
    await waitFor(() => expect(api.callsTo("/automations")).toHaveLength(2));
    api.reply({ "POST /automations/a1/pause": refusal("rate_limited") });
    await chooseRowAction(texts.detail.pause);
    expect(
      await screen.findByText(texts.errors.rate_limited),
    ).toBeInTheDocument();
  });

  it("leaves turning on to an admin when an admin paused it", async () => {
    api.reply({
      "/automations": automationList([
        automation({
          status: "paused",
          pause_reason: "paused_by_admin",
          recipe_key: "newer",
        }),
      ]),
      "POST /automations/a1/resume": automation(),
    });
    const { unmount } = show();
    // One action is left, so it needs no menu.
    await screen.findByRole("button", { name: texts.detail.delete });
    expect(screen.queryByText(texts.detail.resume)).toBeNull();
    expect(screen.queryByText(texts.detail.edit)).toBeNull();
    unmount();
    const owner = show("owner");
    await chooseRowAction(texts.detail.resume);
    await waitFor(() =>
      expect(api.callsTo("/automations/a1/resume", "POST")).toHaveLength(1),
    );
    owner.unmount();
    show("admin");
    await openRowMenu();
    expect(screen.getByText(texts.detail.resume)).toBeInTheDocument();
  });

  it("repeats a failed load", async () => {
    api.reply({ "/automations": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations": automationList() });
    fireEvent.click(retry);
    expect(await screen.findByText("News of the week")).toBeInTheDocument();
  });
});

describe("one automation", () => {
  const show = (patch?: Parameters<typeof automation>[0], state = "on") => {
    api.reply({ "/automations": automationList([automation(patch)], state) });
    return renderWithProviders(
      <AutomationDrawer automationId="a1" {...actions} />,
      { session: testSession("member") },
    );
  };

  it("shows everything that was chosen", async () => {
    api.reply({ "/collections/k1": { name: "Contracts" } });
    show({
      recipe_key: "repeat_question",
      settings: {
        question: "How many days?",
        topic: "Holidays",
        days: 30,
        scope: { mode: "collections", collection_ids: ["k1", "k2"] },
      },
      options: {
        ...automation().options,
        email: true,
        ends_at: "2030-01-31T12:00:00Z",
      },
    });
    expect(await screen.findByText("How many days?")).toBeInTheDocument();
    expect(screen.getByText("Holidays")).toBeInTheDocument();
    expect(screen.getByText("30 days before")).toBeInTheDocument();
    expect(await screen.findByText("Contracts")).toBeInTheDocument();
    expect(await screen.findByText(texts.card.gone)).toBeInTheDocument();
    expect(screen.getByText(texts.detail.emailOn)).toBeInTheDocument();
    expect(screen.getByText(/2030/)).toBeInTheDocument();
    expect(await screen.findByText(texts.cost.low)).toBeInTheDocument();
    expect(
      await screen.findByText(texts.detail.historyEmpty),
    ).toBeInTheDocument();
  });

  it("names broken sources, and survives settings without a place", async () => {
    api.reply({
      "/connectors/connections": { items: [connection("c2", "Broken")] },
    });
    const { unmount } = show({
      recipe_key: "source_problems",
      settings: { scope: { mode: "connections", connection_ids: ["c2"] } },
    });
    expect(await screen.findByText("Broken")).toBeInTheDocument();
    unmount();
    const other = show({ settings: {} });
    expect(await screen.findByText(texts.card.places.all)).toBeInTheDocument();
    other.unmount();
    show({ settings: { scope: { mode: "documents" } }, last_news_at: null });
    expect(await screen.findByText(texts.mine.never)).toBeInTheDocument();
  });

  it("runs now and opens the result", async () => {
    api.reply({
      "POST /automations/a1/run": run({ status: "queued" }),
      "/automations/runs/run-1": run({ kind: "manual" }),
    });
    show();
    await screen.findByText(texts.detail.where);
    press(texts.detail.run);
    fireEvent.click(
      await screen.findByRole("button", { name: texts.detail.openResult }),
    );
    expect(actions.onOpenResult).toHaveBeenCalledWith("r1");
  });

  it("follows a run that works already", async () => {
    api.reply({
      "POST /automations/a1/run": refusal("run_active", { run_id: "run-9" }),
      "/automations/runs/run-9": run({ status: "running", outcome: null }),
    });
    show();
    await screen.findByText(texts.detail.where);
    press(texts.detail.run);
    expect(await screen.findByText(texts.detail.busy)).toBeInTheDocument();
    await waitFor(() =>
      expect(api.callsTo("/automations/runs/run-9")).not.toHaveLength(0),
    );
  });

  it.each([
    [{ outcome: "nothing_new" }, texts.outcome.nothing_new],
    [{ outcome: null, status: "failed" }, texts.outcome.failed],
  ])("says how a run without a result ended", async (patch, text) => {
    api.reply({
      "POST /automations/a1/run": run(),
      "/automations/runs/run-1": run({ result_id: null, ...patch }),
    });
    show();
    await screen.findByText(texts.detail.where);
    press(texts.detail.run);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it.each([
    [refusal("run_active"), texts.errors.run_active],
    [refusal("budget_reached", { run_id: "x" }), texts.errors.budget_reached],
  ])("says why it cannot run", async (error, text) => {
    api.reply({ "POST /automations/a1/run": error });
    show();
    await screen.findByText(texts.detail.where);
    press(texts.detail.run);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("says why it is paused and turns it on", async () => {
    api.reply({ "POST /automations/a1/resume": refusal("scope_empty") });
    show({ status: "paused", pause_reason: "source_removed", unused: true });
    expect(
      await screen.findByText(texts.reason.source_removed),
    ).toBeInTheDocument();
    expect(screen.queryByText(texts.detail.unused)).toBeNull();
    expect(screen.queryByRole("button", { name: texts.detail.run })).toBeNull();
    press(texts.detail.resume);
    expect(
      await screen.findByText(texts.errors.scope_empty),
    ).toBeInTheDocument();
  });

  it("offers nothing that would be refused", async () => {
    show(
      {
        status: "paused",
        pause_reason: "paused_by_admin",
        recipe_key: "newer",
      },
      "disabled_by_admin",
    );
    expect(
      await screen.findByText(texts.reason.paused_by_admin),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: texts.detail.resume }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: texts.detail.edit }),
    ).toBeNull();
  });

  it("asks whether an unread one is still useful", async () => {
    show({ unused: true, status: "active" });
    expect(await screen.findByText(texts.detail.unused)).toBeInTheDocument();
    press(texts.detail.edit);
    expect(actions.onEdit).toHaveBeenCalled();
    press(texts.detail.delete);
    expect(actions.onDelete).toHaveBeenCalled();
  });

  it("explains a neutral pause without alarm", async () => {
    show({ status: "paused", pause_reason: "paused_by_user" });
    expect(
      await screen.findByText(texts.reason.paused_by_user),
    ).toBeInTheDocument();
  });

  it("lists its results and loads more", async () => {
    api.reply({
      "/automations/results": (call: { query: { cursor?: string } }) =>
        call.query.cursor
          ? resultList([resultRow({ id: "r2", counts: { removed: 4 } })])
          : resultList([resultRow({ read: false })], "next"),
    });
    show();
    fireEvent.click(await screen.findByText("2 new documents, 1 changed"));
    expect(actions.onOpenResult).toHaveBeenCalledWith("r1");
    press(texts.detail.more);
    expect(await screen.findByText("4 removed")).toBeInTheDocument();
    expect(api.callsTo("/automations/results")[0].query).toEqual({
      automation_id: "a1",
      limit: "10",
    });
  });

  it("repeats a failed load of the results", async () => {
    api.reply({ "/automations/results": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations/results": resultList() });
    fireEvent.click(retry);
    expect(
      await screen.findByText(texts.detail.historyEmpty),
    ).toBeInTheDocument();
  });

  it("explains a link to one that is gone", async () => {
    api.reply({ "/automations": apiFailure(500) });
    renderWithProviders(<AutomationDrawer automationId="a9" {...actions} />);
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations": automationList() });
    fireEvent.click(retry);
    expect(await screen.findByText(texts.detail.missing)).toBeInTheDocument();
    press(texts.detail.toMine);
    expect(actions.onMissing).toHaveBeenCalled();
  });
});
