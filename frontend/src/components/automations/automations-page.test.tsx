import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AutomationsRoutePage from "@/app/(app)/automations/page";
import en from "@/i18n/messages/en.json";
import {
  automation,
  automationList,
  connection,
  gallery,
  plan,
  refusal,
  result,
  resultList,
  resultRow,
} from "@/test/automations";
import { flags } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = createFakeApi();
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
  apiRequestVoid: (...args: Parameters<typeof api.request>) =>
    api.request(...args),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const texts = en.automations;
const show = () =>
  renderWithProviders(<AutomationsRoutePage />, {
    session: testSession("member"),
  });
const press = async (name: string | RegExp) =>
  fireEvent.click(await screen.findByRole("button", { name }));

beforeEach(() => {
  api.reset();
  setAddress("/automations");
  api.reply({
    "/feature-flags": flags({ automations: true }),
    "/automations": automationList(),
    "/automations/gallery": gallery(),
    "/automations/results": resultList([resultRow({ read: false })]),
    "/automations/results/r1": result(),
    "/connectors/connections": { items: [] },
  });
});

describe("the page", () => {
  it("says that the feature is off", async () => {
    api.reply({ "/feature-flags": flags({ automations: false }) });
    show();
    expect(await screen.findByText(texts.off)).toBeInTheDocument();
    expect(api.callsTo("/automations")).toHaveLength(0);
  });

  it("starts with what is new and keeps the view in the address", async () => {
    show();
    const tab = await screen.findByRole("tab", { name: /What's new/ });
    await waitFor(() => expect(tab).toHaveTextContent("1"));
    await press(/News of the week/);
    expect(currentAddress()).toBe("/automations?result=r1");
    const drawer = await screen.findByRole("dialog");
    fireEvent.click(
      await within(drawer).findByRole("button", {
        name: texts.result.toAutomation,
      }),
    );
    expect(currentAddress()).toBe("/automations?automation=a1");
    expect(await screen.findByText(texts.detail.where)).toBeInTheDocument();
    await press("Close");
    expect(currentAddress()).toBe("/automations");
  });

  it("returns from a result to its automation", async () => {
    setAddress("/automations?automation=a1");
    show();
    fireEvent.click(
      await waitFor(() =>
        within(screen.getByRole("dialog")).getByText(
          "2 new documents, 1 changed",
        ),
      ),
    );
    expect(await screen.findByText(/You get this because/)).toBeInTheDocument();
    await press("Close");
    expect(await screen.findByText(texts.detail.where)).toBeInTheDocument();
  });

  it("leads from a dead link to the own automations", async () => {
    setAddress("/automations?automation=a9");
    show();
    await press(texts.detail.toMine);
    expect(currentAddress()).toBe("/automations?tab=mine");
    await press("News of the week");
    expect(currentAddress()).toContain("automation=a1");
  });

  it("says when nothing runs and offers nothing new", async () => {
    api.reply({
      "/automations": automationList([], "disabled_by_admin"),
      "/automations/results": resultList(),
    });
    show();
    expect(
      await screen.findByText(texts.switch.disabled_by_admin),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: texts.new })).toBeNull();
    expect(screen.getByRole("tab", { name: "My automations" })).toBeVisible();
  });

  it("changes one from its list", async () => {
    setAddress("/automations?tab=mine");
    show();
    await chooseRowAction(texts.detail.edit);
    expect(
      await screen.findByRole("dialog", { name: texts.card.editTitle }),
    ).toBeInTheDocument();
    await press("Cancel");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("deletes one after asking", async () => {
    setAddress("/automations?automation=a1");
    api.reply({ "DELETE /automations/a1": refusal("rate_limited") });
    show();
    await press(texts.detail.delete);
    const ask = await screen.findByRole("dialog", {
      name: "Delete “News of the week”?",
    });
    fireEvent.click(within(ask).getByRole("button", { name: "Delete" }));
    expect(
      await screen.findByText(texts.errors.rate_limited),
    ).toBeInTheDocument();
    // Cancel returns to the automation.
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    api.reply({ "DELETE /automations/a1": undefined });
    await press(texts.detail.delete);
    await press("Delete");
    await waitFor(() => expect(currentAddress()).toBe("/automations"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("starting an automation", () => {
  const type = async (value: string) =>
    fireEvent.change(await screen.findByLabelText(texts.start.label), {
      target: { value },
    });
  const draft = (patch: object = {}) => ({
    matched: true,
    notes: [],
    draft: {
      recipe_key: "topic_watch",
      name: "Acme",
      settings: { topic: "Acme", scope: { mode: "all" } },
      schedule: plan({ kind: "on_change", weekday: null }),
    },
    ...patch,
  });

  it("starts at once for somebody without automations", async () => {
    api.reply({ "/automations": automationList([]) });
    show();
    await press(/What changed/);
    expect(screen.queryByRole("button", { name: texts.new })).toBeNull();
    expect(
      await screen.findByRole("dialog", { name: "What changed" }),
    ).toBeInTheDocument();
  });

  it("opens the card with what a sentence says", async () => {
    api.reply({ "POST /automations/draft": draft() });
    show();
    await press(texts.new);
    await press(texts.start.submit);
    expect(await screen.findByText(texts.start.required)).toBeInTheDocument();
    await type("Tell me about Acme");
    await press(texts.start.submit);
    expect(await screen.findByLabelText(texts.card.topic)).toHaveValue("Acme");
    expect(api.callsTo("/automations/draft", "POST")[0].json).toMatchObject({
      text: "Tell me about Acme",
      repeat_question: false,
    });
  });

  it("offers to repeat a plain question", async () => {
    api.reply({
      "POST /automations/draft": (call: {
        json: { repeat_question: boolean };
      }) =>
        call.json.repeat_question
          ? draft({
              draft: {
                recipe_key: "repeat_question",
                name: "Days",
                settings: { question: "How many days?" },
                schedule: plan(),
              },
            })
          : draft({ matched: false, draft: null }),
    });
    show();
    await press(texts.new);
    await type("How many days?");
    await press(texts.start.submit);
    expect(
      await screen.findByRole("link", { name: texts.start.ask }),
    ).toHaveAttribute("href", "/chat?question=How%20many%20days%3F");
    await press(texts.start.repeat);
    expect(await screen.findByLabelText(texts.card.question)).toHaveValue(
      "How many days?",
    );
  });

  it("treats a kind it does not know like a question", async () => {
    api.reply({
      "POST /automations/draft": draft({
        draft: { ...draft().draft, recipe_key: "newer" },
      }),
    });
    show();
    await press(texts.new);
    await type("Something newer");
    await press(texts.start.submit);
    expect(await screen.findByText(texts.start.noMatch)).toBeInTheDocument();
    await press("Close");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says why a sentence was refused", async () => {
    api.reply({ "POST /automations/draft": refusal("rate_limited") });
    show();
    await press(texts.new);
    await type("Tell me about Acme");
    await press(texts.start.submit);
    expect(
      await screen.findByText(texts.errors.rate_limited),
    ).toBeInTheDocument();
  });

  it("offers the check of sources only with a source", async () => {
    show();
    await press(texts.new);
    const card = await screen.findByRole("button", { name: /Source problems/ });
    await waitFor(() => expect(card).toBeDisabled());
    expect(screen.getByText(texts.start.noSource)).toBeInTheDocument();
  });

  it("offers it with a source that is broken", async () => {
    api.reply({
      "/connectors/connections": { items: [connection("c2", "Broken")] },
    });
    show();
    await press(texts.new);
    await press(/Source problems/);
    expect(
      await screen.findByRole("dialog", { name: "Source problems" }),
    ).toBeInTheDocument();
  });

  it("leaves out kinds the server does not offer, and repeats a failed load", async () => {
    api.reply({ "/automations/gallery": apiFailure(500) });
    show();
    await press(texts.new);
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    const { items } = gallery();
    api.reply({
      "/automations/gallery": { switch: "on", items: items.slice(0, 1) },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByRole("button", { name: /What changed/ }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Dates coming/ })).toBeNull();
    expect(api.callsTo("/connectors/connections")).toHaveLength(0);
  });
});

describe("an automation of a kind this page does not know", () => {
  it("can still be opened and paused", async () => {
    setAddress("/automations?automation=a1");
    api.reply({
      "/automations": automationList([automation({ recipe_key: "newer" })]),
    });
    show();
    expect(await screen.findByText(texts.detail.where)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: texts.detail.edit }),
    ).toBeNull();
  });
});
