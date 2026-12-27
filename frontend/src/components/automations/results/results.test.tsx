import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ResultBody } from "@/components/automations/results/ResultBody";
import { ResultDrawer } from "@/components/automations/results/ResultDrawer";
import { ResultsTab } from "@/components/automations/results/ResultsTab";
import en from "@/i18n/messages/en.json";
import type { AutomationResultPart } from "@/lib/api/automations";
import {
  automation,
  automationList,
  plan,
  refusal,
  result,
  resultList,
  resultRow,
} from "@/test/automations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";

const api = createFakeApi();
const settings = vi.hoisted(() => ({ rich: false }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.request>) => api.request(...args),
  apiRequestVoid: (...args: Parameters<typeof api.request>) =>
    api.request(...args),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/lib/runtime-config", async (original) => ({
  ...(await original<object>()),
  isChatRichAnswersEnabled: () => settings.rich,
}));

const texts = en.automations;
const part = (
  type: AutomationResultPart["type"],
  content: Record<string, unknown> = {},
) => ({ type, content }) as AutomationResultPart;
const row = (group: string, patch: Record<string, unknown> = {}) =>
  part("list", {
    group,
    document_id: "d1",
    title: "Contract",
    at: "2026-12-20T08:00:00Z",
    ...patch,
  });
const dateRow = (patch: Record<string, unknown>) =>
  part("table", {
    group: "dates",
    document_id: "d1",
    title: "Contract",
    kind: "expiry",
    label: null,
    date: "2026-12-31",
    days_left: 11,
    owner: null,
    is_new: false,
    ...patch,
  });
const citation = (index: number, patch: Record<string, unknown> = {}) => ({
  index,
  document_id: `d${index}`,
  chunk_id: `c${index}`,
  filename: `Policy ${index}`,
  page: null,
  snippet: "30 days",
  ...patch,
});

beforeEach(() => {
  api.reset();
  settings.rich = false;
  setAddress("/automations");
});

describe("content of a result", () => {
  const show = (parts: AutomationResultPart[]) =>
    renderWithProviders(<ResultBody result={result({ parts })} />);

  it("shows an answer with links to its sources", () => {
    show([
      part("text", {
        role: "answer",
        text: "You have <b>30</b> days [1].",
        citations: [citation(1), citation(2, { page: 4, chunk_id: null })],
      }),
    ]);
    // Text of a model is text, never HTML.
    expect(screen.getByText(/<b>30<\/b> days/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Policy 1" })).toHaveAttribute(
      "href",
      "/documents/d1?chunk_id=c1",
    );
    expect(
      screen.getByRole("link", { name: "Policy 2, page 4" }),
    ).toHaveAttribute("href", "/documents/d2");
  });

  it("links the numbers in a formatted answer", async () => {
    settings.rich = true;
    show([
      part("text", {
        role: "summary",
        text: "First [1], second [2], third [3].",
        citations: [citation(1), citation(3)],
      }),
    ]);
    await waitFor(() =>
      expect(screen.getAllByRole("link", { name: "Policy 3" })).toHaveLength(2),
    );
    // A number without its source is no link.
    expect(screen.queryByRole("link", { name: "Policy 2" })).toBeNull();
  });

  it("shows fixed sentences and leaves out what it does not know", () => {
    show([
      part("text", { role: "answer" }),
      part("text", { role: "notice", code: "not_found" }),
      part("text", { role: "notice", code: "newer" }),
      part("figures", { name: "more", value: 3 }),
      part("figures", { name: "removed", value: 0 }),
      part("figures", { name: "newer", value: 3 }),
      part("pairs"),
      row("newer"),
      part("hidden"),
    ]);
    expect(screen.getByText(texts.parts.notice.not_found)).toBeInTheDocument();
    expect(screen.getByText("And 3 more")).toBeInTheDocument();
    expect(screen.queryByText(/removed/)).toBeNull();
    expect(screen.queryByText("Contract")).toBeNull();
    expect(screen.getByText(texts.parts.hidden)).toBeInTheDocument();
  });

  it("groups documents and says where they are from", () => {
    show([
      row("new", { source: null }),
      row("new", { document_id: "d2", title: "Price list", source: "Wiki" }),
      row("match", { quote: "Acme pays", page: 2, chunk_id: "c9" }),
    ]);
    const added = screen.getByRole("region", { name: "New" });
    expect(within(added).getAllByRole("listitem")).toHaveLength(2);
    expect(within(added).getByText("Uploaded")).toBeInTheDocument();
    expect(within(added).getByText("Wiki")).toBeInTheDocument();
    const match = screen.getByRole("region", { name: "About this" });
    expect(within(match).getByText("Acme pays")).toBeInTheDocument();
    expect(within(match).getByText("page 2")).toBeInTheDocument();
    expect(within(match).queryByText("Uploaded")).toBeNull();
    expect(within(match).getByRole("link")).toHaveAttribute(
      "href",
      "/documents/d1?chunk_id=c9",
    );
  });

  it("shows dates with the days left", () => {
    show([
      dateRow({ owner: "Mina", is_new: true }),
      dateRow({ kind: "review", days_left: 0 }),
      dateRow({ label: "Notice period", days_left: -2 }),
    ]);
    expect(screen.getByText("in 11 days")).toBeInTheDocument();
    expect(screen.getAllByText(/Dec 31, 2026/)).toHaveLength(3);
    expect(screen.getByText("Responsible: Mina")).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    expect(screen.getByText("Review due")).toBeInTheDocument();
    expect(screen.getByText("today")).toBeInTheDocument();
    expect(screen.getByText("Notice period")).toBeInTheDocument();
    expect(screen.getByText("2 days ago")).toBeInTheDocument();
  });

  it("leads from a broken source to its page", () => {
    const problem = (id: string, code: string) =>
      part("table", {
        group: "source_problems",
        connection_id: id,
        name: `Wiki ${id}`,
        problem: code,
        since: "2026-12-05T08:00:00Z",
        is_new: true,
      });
    show([problem("k1", "sign_in_needed"), problem("k2", "newer")]);
    expect(
      screen.getByText(texts.parts.problem.sign_in_needed),
    ).toBeInTheDocument();
    expect(
      screen.getByText(texts.parts.problem.connection_error),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/^since .*2026/)).toHaveLength(2);
    expect(
      screen.getAllByRole("link", { name: "Fix connection" })[0],
    ).toHaveAttribute("href", "/connectors/k1");
  });

  it("says when there is nothing, or nothing one may see", () => {
    const { unmount } = show([]);
    expect(screen.getByText(texts.result.nothing)).toBeInTheDocument();
    unmount();
    show([part("hidden")]);
    expect(screen.getByText(texts.result.allHidden)).toBeInTheDocument();
  });
});

describe("an opened result", () => {
  const onClose = vi.fn();
  const onOpenAutomation = vi.fn();
  const open = () =>
    renderWithProviders(
      <ResultDrawer
        resultId="r1"
        onClose={onClose}
        onOpenAutomation={onOpenAutomation}
      />,
    );

  it("marks it as read once and takes a rating", async () => {
    api.reply({
      "/automations/results/r1": result({ read: false, late: true }),
      "PUT /automations/results/r1/read": undefined,
      "PUT /automations/results/r1/rating": undefined,
    });
    open();
    expect(
      await screen.findByRole("dialog", { name: "News of the week" }),
    ).toBeInTheDocument();
    expect(screen.getByText(texts.result.late)).toBeInTheDocument();
    await waitFor(() =>
      expect(api.callsTo("/automations/results/r1/read", "PUT")).toHaveLength(
        1,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "No" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "No" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(
      api.callsTo("/automations/results/r1/rating", "PUT")[0].json,
    ).toEqual({ rating: "not_useful" });
    fireEvent.click(
      screen.getByRole("button", { name: texts.result.toAutomation }),
    );
    expect(onOpenAutomation).toHaveBeenCalledWith("a1");
  });

  it.each([
    [{ mode: "all" }, ""],
    [
      { mode: "collections", collection_ids: ["k1"], connection_ids: [] },
      "&collection_id=k1",
    ],
    [{ mode: "documents", document_ids: ["d1", "d2"] }, ""],
  ])("continues in a chat with the same place", async (scope, query) => {
    api.reply({
      "/automations/results/r1": result(),
      "POST /automations/results/r1/follow-up": {
        chat_session_id: "s1",
        scope,
      },
    });
    open();
    fireEvent.click(
      await screen.findByRole("button", { name: texts.result.followUp }),
    );
    await waitFor(() =>
      expect(currentAddress()).toBe(`/chat?session_id=s1${query}`),
    );
  });

  it("says why an action was refused", async () => {
    api.reply({
      "/automations/results/r1": result(),
      "POST /automations/results/r1/follow-up": refusal("result_hidden"),
      "PUT /automations/results/r1/rating": apiFailure(500, "No rating"),
    });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Yes" }));
    expect(await screen.findByText("No rating")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: texts.result.followUp }),
    );
    expect(
      await screen.findByText(texts.errors.result_hidden),
    ).toBeInTheDocument();
  });

  it("offers only what is possible", async () => {
    api.reply({
      "/automations/results/r1": result({
        can: { rate: false, follow_up: false, edit: false },
      }),
    });
    open();
    expect(await screen.findByText(/You get this because/)).toBeInTheDocument();
    expect(screen.queryByText(texts.result.useful)).toBeNull();
    expect(
      screen.queryByRole("button", { name: texts.result.followUp }),
    ).toBeNull();
  });

  it("explains a link to a result that is gone, and repeats a failed load", async () => {
    api.reply({
      "/automations/results/r1": refusal("result_not_found", null, 404),
    });
    const { unmount } = open();
    expect(await screen.findByText(texts.result.goneTitle)).toBeInTheDocument();
    unmount();
    api.reply({ "/automations/results/r1": apiFailure(500) });
    open();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations/results/r1": result() });
    fireEvent.click(retry);
    expect(await screen.findByText(/You get this because/)).toBeInTheDocument();
  });
});

describe("the list of results", () => {
  const onOpen = vi.fn();
  const show = () => renderWithProviders(<ResultsTab onOpen={onOpen} />);

  it("shows new ones first in sight, opens one, and loads more", async () => {
    api.reply({
      "/automations": automationList(),
      "/automations/results": (call: { query: { cursor?: string } }) =>
        call.query.cursor
          ? resultList([
              resultRow({
                id: "r2",
                automation: { id: "a2", name: "Older", recipe_key: "x" },
              }),
            ])
          : resultList([resultRow({ read: false, late: true })], "next"),
    });
    show();
    expect(await screen.findByText("2 new documents, 1 changed")).toBeVisible();
    expect(screen.getByText(/\(late\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /News of the week/ }));
    expect(onOpen).toHaveBeenCalledWith("r1");
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    expect(await screen.findByText("Older")).toBeInTheDocument();
  });

  it("filters for new ones in the address", async () => {
    api.reply({
      "/automations": automationList(),
      "/automations/results": resultList(),
    });
    show();
    fireEvent.change(await screen.findByRole("combobox"), {
      target: { value: "unread" },
    });
    expect(currentAddress()).toBe("/automations?show=unread");
    await waitFor(() =>
      expect(
        api
          .callsTo("/automations/results")
          .some((call) => call.query.unread === "true"),
      ).toBe(true),
    );
  });

  it.each([
    [[automation()], /planned for .*December/],
    [
      [automation({ schedule: plan({ kind: "on_change" }) })],
      texts.results.emptyAny,
    ],
    [[automation({ next_run_at: null })], texts.results.emptyAny],
    [[automation({ status: "paused" })], texts.results.emptyPaused],
  ])("says when to expect the first result", async (items, hint) => {
    api.reply({
      "/automations": automationList(items),
      "/automations/results": resultList(),
    });
    show();
    expect(await screen.findByText(hint)).toBeInTheDocument();
  });

  it("repeats a failed load", async () => {
    api.reply({
      "/automations": automationList([]),
      "/automations/results": apiFailure(500),
    });
    show();
    const retry = await screen.findByRole("button", {
      name: /try again|retry/i,
    });
    api.reply({ "/automations/results": resultList() });
    fireEvent.click(retry);
    expect(
      await screen.findByText(texts.results.emptyTitle),
    ).toBeInTheDocument();
  });
});
