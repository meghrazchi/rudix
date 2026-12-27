import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AbTestPage } from "@/components/evaluations/ab-tests/AbTestPage";
import { AbTestsPage } from "@/components/evaluations/ab-tests/AbTestsPage";
import type { AppRole } from "@/lib/auth-session";
import { page, questionSet } from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({
  request: vi.fn(),
  prompts: vi.fn(),
  bodies: [] as unknown[],
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (url: string, options: { body?: string } = {}) => {
    // This client sends text instead of `json`.
    if (options.body) api.bodies.push(JSON.parse(options.body));
    return api.request(url, options);
  },
}));
vi.mock("@/lib/api/prompt-templates", () => ({
  listPromptTemplates: api.prompts,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const PATH = "/ab-experiments";
const ONE = `${PATH}/test-1`;
const variant = (id: string, patch: object = {}) => ({
  variant_id: id,
  label: `Variant ${id}`,
  approval_status: "approved",
  ...patch,
});
const test = (patch: object = {}) => ({
  experiment_id: "test-1",
  name: "More passages",
  description: "Do more help?",
  evaluation_set_id: "set-1",
  status: "draft",
  created_at: "2026-12-05T00:00:00Z",
  variants: [variant("a"), variant("b")],
  ...patch,
});

beforeEach(() => {
  fake.reset();
  api.bodies.length = 0;
  api.request.mockImplementation(fake.request);
  api.prompts.mockResolvedValue({
    items: [
      { name: "Short", active_version_id: "p1" },
      { name: "Unused", active_version_id: null },
    ],
  });
  setAddress("/evaluations/ab-tests");
  fake.reply({
    "/evaluation-sets": page([questionSet()]),
    [PATH]: page([test()]),
    [ONE]: test(),
    [`${ONE}/runs`]: page([]),
    "/rag-profiles": page([{ profile_id: "s1", name: "Wide", version: 2 }]),
    "/model-profiles": {
      items: [{ profile_name: "fast" }, { profile_name: "fast" }],
    },
  });
});

const list = (role: AppRole = "admin") =>
  renderWithProviders(<AbTestsPage />, { session: testSession(role) });
const detail = async (role: AppRole = "admin") => {
  renderWithProviders(<AbTestPage testId="test-1" />, {
    session: testSession(role),
  });
  await screen.findByRole("heading", { level: 1, name: "More passages" });
};
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const row = async (name: string) =>
  (await screen.findAllByText(name))[0].closest("tr") as HTMLElement;

describe("A/B tests", () => {
  it("lists them page by page", async () => {
    fake.reply({
      [PATH]: ({ query }: FakeCall) =>
        page(
          [
            query.offset === "25"
              ? test({ experiment_id: "z", name: "Old", status: "failed" })
              : test({ variants: undefined, evaluation_set_id: "gone" }),
          ],
          26,
        ),
    });
    list("viewer");
    expect(await row("More passages")).toHaveTextContent("-0Not started");
    press("Next page");
    expect(await row("Old")).toHaveTextContent("Policies2Failed");
    expect(currentAddress()).toBe("/evaluations/ab-tests?page=2");
    expect(screen.queryByRole("button", { name: "New A/B test" })).toBeNull();
  });

  it("offers a second try, and explains an empty list", async () => {
    fake.reply({ [PATH]: apiFailure(500) });
    list();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [PATH]: page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No A/B tests yet")).toBeInTheDocument();
  });

  it("creates one with a set from the list, and opens it", async () => {
    fake.reply({ [`POST ${PATH}`]: test({ experiment_id: "new" }) });
    list();
    await row("More passages");
    press("New A/B test");
    await screen.findByRole("option", { name: "Policies" });
    press("Create test");
    expect(await screen.findAllByText("Fill in this field.")).toHaveLength(2);
    fill("Name", "Short answers");
    fill("Question set", "set-1");
    fill("What do you want to find out?", "Are they enough?");
    press("Create test");
    await waitFor(() =>
      expect(currentAddress()).toBe("/evaluations/ab-tests/new"),
    );
    expect(api.bodies[0]).toEqual({
      name: "Short answers",
      evaluation_set_id: "set-1",
      description: "Are they enough?",
    });
  });

  it("leaves out an empty description, and says why it failed", async () => {
    fake.reply({ [`POST ${PATH}`]: apiFailure(500, "Busy") });
    list();
    await row("More passages");
    press("New A/B test");
    await screen.findByRole("option", { name: "Policies" });
    fill("Name", "Short answers");
    fill("Question set", "set-1");
    press("Create test");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    expect(api.bodies[0]).not.toHaveProperty("description");
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("one A/B test", () => {
  it("names what is different about each variant", async () => {
    fake.reply({
      [ONE]: test({
        status: "failed",
        variants: [
          variant("a"),
          variant("b", {
            rag_profile_id: "s1",
            model_profile_key: "fast",
            prompt_template_version_id: "p1",
          }),
          variant("c", {
            rag_profile_id: "gone",
            prompt_template_version_id: "old",
          }),
        ],
      }),
      "/evaluation-sets": page([]),
    });
    await detail("viewer");
    expect(await row("Variant a")).toHaveTextContent("As in the workspace");
    await waitFor(async () =>
      expect(await row("Variant b")).toHaveTextContent(
        "Search setup: Wide, Model setup: fast, Instructions: Short",
      ),
    );
    expect(await row("Variant c")).toHaveTextContent(
      "Another search setup, Other instructions",
    );
    expect(
      screen.getByRole("link", { name: "Open question set" }),
    ).toHaveAttribute("href", "/evaluations/sets/set-1");
    expect(screen.queryByRole("button", { name: "Start test" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add variant" })).toBeNull();
  });

  it("starts with two variants, and says why it could not", async () => {
    fake.reply({ [`POST ${ONE}/runs`]: apiFailure(500, "Busy") });
    await detail();
    press("Start test");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({ [`POST ${ONE}/runs`]: {} });
    press("Start test");
    await waitFor(() => expect(screen.queryByText("Busy")).toBeNull());
  });

  it("asks for two variants first", async () => {
    fake.reply({ [ONE]: test({ variants: undefined }) });
    await detail();
    expect(
      screen.getByText("Add at least two variants to start the test."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start test" })).toBeDisabled();
  });

  it("adds a variant from lists, without typing an id", async () => {
    fake.reply({ [`POST ${ONE}/variants`]: apiFailure(500, "Busy") });
    await detail();
    press("Add variant");
    const dialog = await screen.findByRole("dialog");
    const add = within(dialog).getByRole("button", { name: "Add variant" });
    expect(add).toBeDisabled();
    fill("Name", " Wide search ");
    fireEvent.click(add);
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    expect(api.bodies[0]).toEqual({ label: "Wide search" });
    await screen.findByRole("option", { name: "Wide" });
    // Instructions without an active version cannot be chosen.
    expect(screen.queryByRole("option", { name: "Unused" })).toBeNull();
    fill("Search setup", "s1");
    fill("Model setup", "fast");
    fill("Instructions for the model", "p1");
    fake.reply({ [`POST ${ONE}/variants`]: variant("c") });
    fireEvent.click(add);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.bodies[1]).toEqual({
      label: "Wide search",
      rag_profile_id: "s1",
      rag_profile_version: 2,
      model_profile_key: "fast",
      prompt_template_version_id: "p1",
    });
    press("Add variant");
    await screen.findByRole("dialog");
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("says when the lists to choose from do not load", async () => {
    fake.reply({
      "/rag-profiles": apiFailure(500, "No lists"),
      "/model-profiles": apiFailure(500, "No lists"),
    });
    api.prompts.mockRejectedValue(apiFailure(500, "No lists"));
    await detail();
    press("Add variant");
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("No lists")).toBeInTheDocument();
    for (const list of within(dialog).getAllByRole("combobox")) {
      expect(within(list).getAllByRole("option")).toHaveLength(1);
    }
  });

  it("approves and rejects an open variant", async () => {
    fake.reply({
      [ONE]: test({
        variants: [
          variant("a", { approval_status: "pending" }),
          variant("b", { approval_status: "pending" }),
        ],
      }),
      [`POST ${ONE}/variants/a/approve`]: {},
      [`POST ${ONE}/variants/b/reject`]: {},
    });
    await detail();
    await chooseRowAction("Approve", "Variant a");
    await waitFor(() =>
      expect(fake.callsTo(`${ONE}/variants/a/approve`, "POST")).toHaveLength(1),
    );
    await chooseRowAction("Reject", "Variant b");
    await waitFor(() =>
      expect(fake.callsTo(`${ONE}/variants/b/reject`, "POST")).toHaveLength(1),
    );
  });

  it("removes a variant after asking", async () => {
    fake.reply({ [`DELETE ${ONE}/variants/a`]: apiFailure(500, "Busy") });
    await detail();
    const remove = () =>
      fireEvent.click(screen.getAllByRole("button", { name: "Remove" })[0]);
    remove();
    let dialog = await screen.findByRole("dialog");
    const confirm = () =>
      fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    confirm();
    expect(await within(dialog).findByText("Busy")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText("Busy")).toBeNull();
    fake.reply({ [`DELETE ${ONE}/variants/a`]: null });
    remove();
    dialog = await screen.findByRole("dialog");
    confirm();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("deletes the test after asking, and goes back to the list", async () => {
    fake.reply({ [`DELETE ${ONE}`]: null });
    await detail();
    const menu = async () => {
      // One action of the page stays visible as a button.
      press("Delete test");
      return screen.findByRole("dialog");
    };
    let dialog = await menu();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    dialog = await menu();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete test" }),
    );
    await waitFor(() => expect(currentAddress()).toBe("/evaluations/ab-tests"));
  });

  it("offers a second try when it does not load", async () => {
    fake.reply({ [ONE]: apiFailure(500) });
    renderWithProviders(<AbTestPage testId="test-1" />, {
      session: testSession("viewer"),
    });
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [ONE]: test() });
    fireEvent.click(retry);
    expect(
      await screen.findByRole("heading", { level: 1, name: "More passages" }),
    ).toBeInTheDocument();
  });
});

describe("result of an A/B test", () => {
  const summary = (id: string, patch: object = {}) => ({
    variant_id: id,
    variant_label: `Setup ${id}`,
    status: "completed",
    evaluation_run_id: `run-${id}`,
    error_detail: null,
    metrics_summary: {},
    deltas_vs_reference: [],
    ...patch,
  });
  const run = (variant_summaries: object[], status = "completed") => ({
    experiment_run_id: "er-1",
    status,
    variant_summaries,
  });

  it("puts the variants side by side against the first", async () => {
    fake.reply({
      [`${ONE}/runs`]: page([
        run([
          summary("a", {
            metrics_summary: { overall_score: 0.5, note: "x" },
          }),
          summary("b", {
            metrics_summary: { overall_score: 0.8 },
            deltas_vs_reference: [
              { metric: "overall_score", delta: 0.3, improved: true },
            ],
          }),
          summary("c", {
            metrics_summary: { overall_score: 0.4 },
            deltas_vs_reference: [
              { metric: "overall_score", delta: -0.1, improved: false },
            ],
          }),
          summary("d", {
            metrics_summary: { overall_score: 0.5 },
            deltas_vs_reference: [
              { metric: "overall_score", delta: 0, improved: false },
            ],
          }),
          summary("e", {
            deltas_vs_reference: undefined,
            error_detail: "No model",
            evaluation_run_id: null,
          }),
        ]),
      ]),
    });
    await detail();
    expect(await row("Setup a")).toHaveTextContent("Done50%Open");
    expect(await row("Setup b")).toHaveTextContent("80%, better");
    expect(await row("Setup c")).toHaveTextContent("40%, worse");
    expect(await row("Setup d")).toHaveTextContent("Done50%Open");
    expect(await row("Setup e")).toHaveTextContent("No model--");
    expect(screen.getAllByRole("link", { name: "Open" })[0]).toHaveAttribute(
      "href",
      "/evaluations/runs/run-a",
    );
    expect(
      screen.queryByRole("button", { name: "Finish and compare" }),
    ).toBeNull();
  });

  it("says honestly when no check was started, and can be finished", async () => {
    const FINISH = `POST ${ONE}/runs/er-1/finalize`;
    fake.reply({
      [`${ONE}/runs`]: page([
        run(
          [summary("a", { evaluation_run_id: null, status: "queued" })],
          "running",
        ),
      ]),
      [FINISH]: apiFailure(500, "Busy"),
    });
    await detail();
    expect(
      await screen.findByText(/No check was started for these variants/),
    ).toBeInTheDocument();
    press("Finish and compare");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({ [FINISH]: {}, [`${ONE}/runs`]: page([]) });
    press("Finish and compare");
    expect(await screen.findByText("No result yet")).toBeInTheDocument();
  });

  it("offers a second try when the result does not load", async () => {
    fake.reply({ [`${ONE}/runs`]: apiFailure(500) });
    await detail();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [`${ONE}/runs`]: page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No result yet")).toBeInTheDocument();
  });
});
