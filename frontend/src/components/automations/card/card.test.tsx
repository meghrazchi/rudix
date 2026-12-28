import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AutomationCard } from "@/components/automations/card/AutomationCard";
import type { CardStart } from "@/components/automations/card/card-schema";
import en from "@/i18n/messages/en.json";
import {
  automation,
  connection,
  gallery,
  plan,
  refusal,
  result,
  run,
} from "@/test/automations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";

const api = createFakeApi();
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const texts = en.automations.card;
const onClose = vi.fn();
const start = (patch: Partial<CardStart> = {}): CardStart => ({
  recipe: "weekly_changes",
  name: "What changed",
  settings: { scope: { mode: "all" } },
  schedule: plan(),
  notes: [],
  ...patch,
});
const open = (patch?: Partial<CardStart>) =>
  renderWithProviders(
    <AutomationCard start={start(patch)} onClose={onClose} />,
  );
const field = (label: string) => screen.findByLabelText(label);
const change = async (label: string, value: string) =>
  fireEvent.change(await field(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const created = () => api.callsTo("/automations", "POST");

beforeEach(() => {
  api.reset();
  onClose.mockReset();
  setAddress("/automations");
  api.reply({
    "/automations/gallery": gallery(),
    "POST /automations": automation(),
    "/collections": { items: [{ collection_id: "k1", name: "Contracts" }] },
    "/documents": { items: [{ document_id: "d1", filename: "Lease.pdf" }] },
    "/connectors/available": { items: [connection("c1", "Wiki")] },
    "/connectors/connections": {
      items: [connection("c1", "Wiki"), connection("c2", "Broken")],
    },
  });
});

describe("a new automation", () => {
  it("shows a real result before it is turned on", async () => {
    api.reply({
      "POST /automations/preview": run({ status: "queued", result_id: null }),
      "/automations/runs/run-1": run(),
      "/automations/results/r1": result({
        parts: [
          {
            type: "list",
            content: {
              group: "new",
              document_id: "d1",
              title: "Lease",
              at: "2026-12-20T08:00:00Z",
              source: null,
            },
          },
        ],
      }),
    });
    open();
    await field(texts.when);
    expect(screen.getByText(en.automations.cost.low)).toBeInTheDocument();
    press(texts.preview);
    expect(await screen.findByText("Lease")).toBeInTheDocument();
    expect(api.callsTo("/automations/preview", "POST")[0].json).toEqual({
      recipe_key: "weekly_changes",
      settings: { scope: { mode: "all" } },
      answer_language: "auto",
    });
    press(texts.turnOn);
    expect(
      await screen.findByRole("dialog", { name: texts.doneTitle }),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/December/);
    expect(created()[0].json).toMatchObject({
      name: "What changed",
      preview_run_id: "run-1",
      schedule: { kind: "weekly", weekday: "monday" },
      options: { email: false, ends_at: null },
    });
    press(texts.see);
    expect(onClose).toHaveBeenCalled();
    expect(currentAddress()).toBe("/automations?tab=mine");
  });

  it("asks for a new preview when the settings change", async () => {
    api.reply({
      "POST /automations/preview": run(),
      "/automations/runs/run-1": run({
        outcome: "nothing_new",
        result_id: null,
      }),
    });
    open();
    await field(texts.when);
    press(texts.preview);
    expect(await screen.findByText(texts.previewNothing)).toBeInTheDocument();
    // Another time needs no new preview, another place does.
    await change(texts.when, "daily");
    expect(screen.getByRole("button", { name: texts.turnOn })).toBeVisible();
    await change(texts.where, "collections");
    expect(screen.getByRole("button", { name: texts.preview })).toBeVisible();
    expect(screen.queryByText(texts.previewNothing)).toBeNull();
  });

  it("waits while the model is busy, and can be turned on without a preview", async () => {
    api.reply({
      "POST /automations/preview": run({ status: "queued" }),
      "/automations/runs/run-1": run({
        status: "queued",
        outcome: null,
        result_id: null,
        retry_at: "2026-12-27T10:00:00Z",
      }),
    });
    open();
    await field(texts.when);
    press(texts.preview);
    expect(await screen.findByText(texts.previewSlow)).toBeInTheDocument();
    press(texts.skip);
    await screen.findByRole("dialog", { name: texts.doneTitle });
    expect(created()[0].json).toMatchObject({ preview_run_id: null });
    press("Close");
  });

  it.each([
    ["failed", texts.previewFailed],
    ["budget_reached", en.automations.outcome.budget_reached],
    ["quota_reached", en.automations.outcome.quota_reached],
    [null, texts.previewFailed],
  ])("says why there is no preview: %s", async (outcome, text) => {
    api.reply({
      "POST /automations/preview": run(),
      "/automations/runs/run-1": run({
        status: "failed",
        outcome,
        result_id: null,
      }),
    });
    open();
    await field(texts.when);
    press(texts.preview);
    expect(await screen.findByText(text)).toBeInTheDocument();
    // Trying again stays possible.
    expect(screen.getByRole("button", { name: texts.preview })).toBeEnabled();
  });

  it("shows refusals and keeps what was typed", async () => {
    api.reply({
      "POST /automations/preview": refusal("rate_limited", null, 429),
      "POST /automations": refusal("automation_limit_reached", {
        limit: 10,
        scope: "person",
      }),
    });
    open({ recipe: "topic_watch", notes: ["place_not_found", "newer"] });
    expect(
      await screen.findByText(texts.notes.place_not_found),
    ).toBeInTheDocument();
    press(texts.preview);
    expect(await screen.findByText(texts.invalid.topic)).toBeInTheDocument();
    await change(texts.topic, "Acme");
    press(texts.preview);
    expect(
      await screen.findByText(en.automations.errors.rate_limited),
    ).toBeInTheDocument();
    press(texts.skip);
    expect(
      await screen.findByText(/You have 10 active automations/),
    ).toBeInTheDocument();
    expect(await field(texts.topic)).toHaveValue("Acme");
  });

  it("opens the options when a mistake is in there", async () => {
    open({ name: "", recipe: "dates_ahead", settings: { days: 45 } });
    await change(texts.days, "90");
    expect(screen.getByText("45 days before")).toBeInTheDocument();
    const more = screen.getByText(texts.advanced).closest("details")!;
    expect(more).not.toHaveAttribute("open");
    for (const name of Object.values(texts.dateKinds)) {
      fireEvent.click(screen.getByLabelText(name));
    }
    press(texts.skip);
    expect(await screen.findByText(texts.invalid.name)).toBeInTheDocument();
    expect(screen.getByText(texts.invalid.dates)).toBeInTheDocument();
    expect(more).toHaveAttribute("open");
    // It costs nothing, so there is no price limit and no language to choose.
    expect(screen.queryByLabelText(texts.maxCost)).toBeNull();
    expect(screen.getByText(en.automations.cost.none)).toBeInTheDocument();
  });

  it("offers the fields of each kind of plan", async () => {
    open({ recipe: "repeat_question", settings: { question: "How many?" } });
    expect(await field(texts.question)).toHaveValue("How many?");
    await change(texts.when, "monthly");
    await change(texts.day, "40");
    press(texts.preview);
    expect(await screen.findByText(texts.invalid.day)).toBeInTheDocument();
    await change(texts.when, "monthly_first");
    await change(texts.weekday, "friday");
    expect(screen.getByText(/The first Friday/)).toBeInTheDocument();
    await change(texts.when, "manual");
    expect(screen.queryByLabelText(texts.time)).toBeNull();
    expect(screen.queryByLabelText(texts.timezone)).toBeNull();
  });

  it("offers how often a change may be told", async () => {
    open({
      recipe: "topic_watch",
      schedule: plan({ kind: "on_change", weekday: null }),
    });
    await change(texts.atMost, "hourly");
    expect(
      screen.getByText(en.automations.when.on_change.hourly),
    ).toBeInTheDocument();
  });

  it("needs no preview for an answer that is already there", async () => {
    open({
      recipe: "repeat_question",
      settings: { question: "How many days?", scope: { mode: "all" } },
      based: true,
    });
    expect(await screen.findByText(texts.based)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: texts.turnOn })).toBeVisible();
    await change(texts.question, "How many weeks?");
    expect(screen.queryByText(texts.based)).toBeNull();
    expect(screen.getByRole("button", { name: texts.preview })).toBeVisible();
  });

  it("works for a kind that left the gallery, and repeats a failed load", async () => {
    api.reply({ "/automations/gallery": apiFailure(500) });
    open();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations/gallery": { items: [], switch: "on" } });
    fireEvent.click(retry);
    const when = await field(texts.when);
    expect(within(when).getAllByRole("option")).toHaveLength(1);
    expect(screen.queryByText(en.automations.cost.low)).toBeNull();
  });
});

describe("where to look", () => {
  const add = async (name: string | RegExp) => {
    fireEvent.focus(await field(texts.add));
    fireEvent.mouseDown(await screen.findByRole("option", { name }));
  };

  it.each([
    ["collections", /Contracts/, { collection_ids: ["k1"] }],
    ["documents", /Lease/, { document_ids: ["d1"] }],
    ["connections", /Wiki/, { connection_ids: ["c1"] }],
  ])("adds %s by name", async (mode, name, ids) => {
    open();
    await change(texts.where, mode);
    press(texts.skip);
    expect(await screen.findByText(texts.invalid.place)).toBeInTheDocument();
    await add(name);
    const chosen = await screen.findByRole("list", { name: texts.chosen });
    expect(within(chosen).getByText(name)).toBeInTheDocument();
    // The same place twice changes nothing.
    await add(name);
    expect(within(chosen).getAllByRole("listitem")).toHaveLength(1);
    press(texts.skip);
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(created()[0].json).toMatchObject({
      settings: { scope: { mode, ...ids } },
    });
  });

  it("offers only sources for the check of sources, also broken ones", async () => {
    open({
      recipe: "source_problems",
      schedule: plan({ kind: "on_change", weekday: null }),
    });
    const where = await field(texts.where);
    expect(within(where).getAllByRole("option")).toHaveLength(2);
    await change(texts.where, "connections");
    await add(/Broken/);
    expect(
      await screen.findByRole("button", { name: "Remove Broken" }),
    ).toBeInTheDocument();
    press("Remove Broken");
    expect(screen.queryByRole("list", { name: texts.chosen })).toBeNull();
  });

  it("names stored places, says which are gone, and stops at fifty", async () => {
    const ids = Array.from({ length: 50 }, (_, index) => `k${index}`);
    api.reply({
      "/collections/k0": { name: "Contracts" },
      "/collections/k1": { name: "Offers" },
    });
    open({
      settings: { scope: { mode: "collections", collection_ids: ids } },
    });
    expect(await screen.findByText("Offers")).toBeInTheDocument();
    expect(await screen.findAllByText(texts.gone)).toHaveLength(48);
    expect(screen.queryByLabelText(texts.add)).toBeNull();
    press("Remove Offers");
    expect(await field(texts.add)).toBeInTheDocument();
  });

  it("names stored documents and connections", async () => {
    api.reply({ "/documents/d1": { filename: "Lease.pdf" } });
    const { unmount } = open({
      settings: { scope: { mode: "documents", document_ids: ["d1"] } },
    });
    expect(await screen.findByText("Lease.pdf")).toBeInTheDocument();
    unmount();
    open({
      settings: {
        scope: { mode: "connections", connection_ids: ["c1", "c9"] },
      },
    });
    expect(await screen.findByText("Wiki")).toBeInTheDocument();
    expect(await screen.findByText(texts.gone)).toBeInTheDocument();
  });
});

describe("changing an automation", () => {
  const stored = automation({
    recipe_key: "topic_watch",
    settings: { topic: "Acme", scope: { mode: "all" } },
  });
  const edit = () =>
    open({
      recipe: "topic_watch",
      name: stored.name,
      settings: stored.settings,
      automation: stored,
    });

  it("saves with the version it started from and says what is forgotten", async () => {
    api.reply({ "PATCH /automations/a1": stored });
    edit();
    expect(
      await screen.findByRole("dialog", { name: texts.editTitle }),
    ).toBeInTheDocument();
    await field(texts.topic);
    expect(screen.queryByText(texts.forgets)).toBeNull();
    await change(texts.topic, "Nadir");
    expect(screen.getByText(texts.forgets)).toBeInTheDocument();
    press(texts.save);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(api.callsTo("/automations/a1", "PATCH")[0].json).toMatchObject({
      revision: 3,
      settings: { topic: "Nadir" },
    });
  });

  it("says when somebody changed it meanwhile", async () => {
    api.reply({ "PATCH /automations/a1": refusal("revision_conflict") });
    edit();
    await field(texts.topic);
    act(() => press(texts.save));
    expect(
      await screen.findByText(en.automations.errors.revision_conflict),
    ).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
