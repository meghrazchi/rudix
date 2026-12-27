import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  checkDefaults,
  checkSchema,
  settingsKey,
  toRunOptions,
} from "@/components/evaluations/check/check-schema";
import { CheckQualityButton } from "@/components/evaluations/shared/CheckQualityButton";
import { codedError, flags, page, questionSet } from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn(), splittings: vi.fn() }));
vi.mock("@/lib/api/chunking-profiles", () => ({
  listChunkingProfiles: api.splittings,
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const ESTIMATE = {
  dry_run: true,
  questions: 2,
  items: 2,
  within_item_limit: true,
  estimate: { cost_usd_low: 0.1, cost_usd_high: 0.25 },
  judge: null,
};
type Sent = {
  config: Record<string, unknown>;
  evaluation_set_id: string;
  dry_run?: boolean;
};

let estimate: unknown;
let start: unknown;

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress("/evaluations");
  estimate = ESTIMATE;
  start = { evaluation_run_id: "run-9" };
  api.splittings.mockResolvedValue({
    profiles: Array.from({ length: 7 }, (_, index) => ({
      profile_id: `c${index}`,
      name: `Cut ${index}`,
    })),
  });
  fake.reply({
    "/feature-flags": flags({ evaluation_run_engine_v2: true }),
    "/evaluation-sets": page([
      questionSet(),
      questionSet({
        evaluation_set_id: "set-2",
        name: "Drafts",
        status: "draft",
      }),
    ]),
    "/evaluation-sets/set-1/versions": {
      items: [{ version_id: "v2", version_number: 2 }],
    },
    "/model-profiles": {
      items: [
        { profile_name: "a", base_model: "big" },
        { profile_name: "b", base_model: "big" },
      ],
    },
    "/documents": {
      items: [{ document_id: "d1", filename: "a.pdf" }],
      total: 1,
    },
    "POST /evaluations/run": ({ json }: FakeCall) =>
      (json as Sent).dry_run ? estimate : start,
  });
});

const settle = () =>
  act(async () => {
    await new Promise((done) => setTimeout(done, 650));
  });
const sent = () =>
  fake.callsTo("/evaluations/run", "POST").map((call) => call.json as Sent);
const starts = () => sent().filter((body) => !body.dry_run);
const estimates = () => sent().filter((body) => body.dry_run);

async function open(setId?: string) {
  renderWithProviders(<CheckQualityButton setId={setId} />, {
    session: testSession("admin"),
  });
  fireEvent.click(screen.getByRole("button", { name: "Check quality" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByLabelText("Question set");
  return dialog;
}
const begin = () =>
  fireEvent.click(screen.getByRole("button", { name: "Start" }));

describe("settings of a check", () => {
  it("sends only what was chosen", () => {
    expect(
      toRunOptions(checkDefaults, { engineV2: false, draft: true }),
    ).toEqual({ rerank: true });
    expect(
      toRunOptions(checkDefaults, { engineV2: true, draft: true }),
    ).toEqual({ rerank: true, allow_draft: true });
  });

  it("leaves out what the earlier engine refuses", () => {
    const form = {
      ...checkDefaults,
      name: " Friday ",
      modelName: "big",
      topK: "5",
      documents: [{ id: "d1", name: "a.pdf" }],
      chunkingProfileIds: ["c1"],
      faithfulness: true,
      relevance: true,
      correctness: true,
      judgeModel: "judge",
      datasetVersion: "2",
      executor: "agent_task" as const,
      split: "test" as const,
      trials: "3",
      maxCost: "1.5",
    };
    const both = {
      rerank: true,
      run_name: "Friday",
      model_name: "big",
      top_k: 5,
      selected_document_ids: ["d1"],
      comparison_targets: [{ chunking_profile_id: "c1" }],
    };
    const metrics = {
      faithfulness: true,
      answer_relevance: true,
      judge_model_name: "judge",
    };
    expect(toRunOptions(form, { engineV2: false, draft: false })).toEqual({
      ...both,
      metric_options: metrics,
    });
    expect(toRunOptions(form, { engineV2: true, draft: false })).toEqual({
      ...both,
      metric_options: { ...metrics, correctness: true },
      dataset_version: 2,
      executor: "agent_task",
      split: "test",
      trials: 3,
      max_cost_usd: 1.5,
    });
  });

  it("refuses numbers outside the limits of the server", () => {
    const ok = (patch: object) =>
      checkSchema.safeParse({ ...checkDefaults, setId: "s", ...patch }).success;
    expect([
      ok({}),
      ok({ topK: "201" }),
      ok({ topK: "1.5" }),
      ok({ maxCost: "1.5" }),
      ok({ trials: "x" }),
    ]).toEqual([true, false, false, true, false]);
  });

  it("gives the same settings the same key", () => {
    expect(settingsKey("s", { top_k: 5 })).toBe(settingsKey("s", { top_k: 5 }));
    expect(settingsKey("s", { top_k: 5 })).not.toBe(
      settingsKey("s", { top_k: 6 }),
    );
  });
});

describe("check quality", () => {
  it("is not offered to people who may not start one", () => {
    renderWithProviders(<CheckQualityButton />, {
      session: testSession("member"),
    });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows the cost, then starts and opens the check", async () => {
    await open("set-1");
    await settle();
    expect(await screen.findByText("About $0.10 to $0.25")).toBeInTheDocument();
    expect(screen.getByText("2 questions.")).toBeInTheDocument();
    begin();
    await waitFor(() =>
      expect(currentAddress()).toBe("/evaluations/runs/run-9"),
    );
    expect(starts()).toEqual([
      { evaluation_set_id: "set-1", config: { rerank: true } },
    ]);
  });

  it("asks for a set before anything else, and can be closed", async () => {
    await open();
    begin();
    expect(
      await screen.findByText("Choose a question set."),
    ).toBeInTheDocument();
    await settle();
    expect(estimates()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("says what the estimate means for this set", async () => {
    estimate = {
      ...ESTIMATE,
      questions: 1,
      items: 3,
      within_item_limit: false,
      dataset_version: 4,
      draft: true,
      estimate: { unpriced: true },
      judge: { same_model_as_answer: true, blocked: true },
    };
    await open("set-2");
    await settle();
    for (const text of [
      "Cost unknown: a model has no price.",
      /1 question\. 3 answers in total\. Published version 4/,
      /never published/,
      "The judge is the same model that answers.",
      /do not allow the judge's provider/,
      /Too many answers for one check/,
    ]) {
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
    expect(estimates()[0].config).toEqual({
      rerank: true,
      allow_draft: true,
    });
  });

  it("starts even when the estimate failed, and says why a start failed", async () => {
    estimate = apiFailure(500);
    start = codedError("dataset_not_published");
    await open("set-1");
    await settle();
    expect(
      await screen.findByText(/The cost could not be estimated/),
    ).toBeInTheDocument();
    begin();
    expect(
      await screen.findByText("Publish the question set first."),
    ).toBeInTheDocument();
  });

  it("offers every setting of the newer engine, closed until asked for", async () => {
    await open("set-1");
    expect(screen.queryByLabelText(/^Model$/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Advanced"));
    fireEvent.change(await screen.findByLabelText("Name of this check"), {
      target: { value: "x".repeat(121) },
    });
    fireEvent.change(screen.getByLabelText("Number of passages"), {
      target: { value: "999" },
    });
    await screen.findByText("Cut 6");
    for (let index = 0; index < 7; index += 1) {
      fireEvent.click(screen.getByLabelText(`Cut ${index}`));
    }
    begin();
    expect(await screen.findByText("Choose six at most.")).toBeInTheDocument();
    expect(screen.getByText("This text is too long.")).toBeInTheDocument();
    expect(
      screen.getByText("This number is not allowed here."),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Name of this check"), {
      target: { value: "Friday" },
    });
    fireEvent.change(screen.getByLabelText("Number of passages"), {
      target: { value: "8" },
    });
    fireEvent.click(screen.getByLabelText("Cut 6"));
    expect(screen.queryByLabelText("Model of the judge")).toBeNull();
    fireEvent.click(screen.getByLabelText("Is it correct?"));
    fireEvent.change(await screen.findByLabelText("Model of the judge"), {
      target: { value: "big" },
    });
    await screen.findByRole("option", { name: "Version 2" });
    fireEvent.change(screen.getByLabelText("Version of the set"), {
      target: { value: "2" },
    });
    fireEvent.change(screen.getByLabelText("Which questions"), {
      target: { value: "test" },
    });
    fireEvent.change(screen.getByLabelText("Only these documents"), {
      target: { value: "a" },
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: "a.pdf" }));
    begin();
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0].config).toMatchObject({
      run_name: "Friday",
      top_k: 8,
      metric_options: { correctness: true, judge_model_name: "big" },
      dataset_version: 2,
      split: "test",
      selected_document_ids: ["d1"],
    });
    expect(starts()[0].config.comparison_targets).toHaveLength(6);
  });

  it("forgets the version when another set is chosen", async () => {
    await open("set-1");
    fireEvent.click(screen.getByText("Advanced"));
    await screen.findByRole("option", { name: "Version 2" });
    fireEvent.change(screen.getByLabelText("Version of the set"), {
      target: { value: "2" },
    });
    fireEvent.change(screen.getByLabelText("Question set"), {
      target: { value: "set-2" },
    });
    begin();
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0].config).not.toHaveProperty("dataset_version");
  });

  it("shows only what works while the newer engine is off", async () => {
    fake.reply({ "/feature-flags": flags() });
    api.splittings.mockResolvedValue({ profiles: [] });
    await open("set-2");
    fireEvent.click(screen.getByText("Advanced"));
    await screen.findByLabelText("Number of passages");
    for (const label of [
      "Is it correct?",
      "Version of the set",
      "Which questions",
      "How to answer",
      "Cost limit (USD)",
      "Ask each question how often?",
    ]) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    begin();
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0].config).toEqual({ rerank: true });
  });

  it("offers a second try when the sets do not load", async () => {
    const sets = page([questionSet()]);
    fake.reply({ "/evaluation-sets": apiFailure(500) });
    renderWithProviders(<CheckQualityButton />, {
      session: testSession("owner"),
    });
    fireEvent.click(screen.getByRole("button", { name: "Check quality" }));
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ "/evaluation-sets": sets });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Question set")).toBeInTheDocument();
  });
});
