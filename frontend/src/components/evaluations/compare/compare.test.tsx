import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ComparePage } from "@/components/evaluations/compare/ComparePage";
import type { AppRole } from "@/lib/auth-session";
import { page, runDetail, runResult, runRow } from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn(), download: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("@/lib/evaluations/run-format", async (original) => ({
  ...(await original<object>()),
  downloadBlob: api.download,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const RUN = "/evaluations/runs/run-1";
const REFERENCE = "/evaluation-sets/set-1/reference-run";
const OLD = runRow({
  evaluation_run_id: "run-0",
  run_name: "Thursday check",
  created_at: "2026-12-04T00:00:00Z",
});
const REPORT = {
  comparable: true,
  fingerprint_differences: [
    { field: "top_k", reference: 5, candidate: 8 },
    { field: "model_name", reference: null, candidate: null },
  ],
  metrics: {
    "retrieval.mrr": {
      reference: 0.5,
      candidate: 0.7,
      difference: 0.2,
      improvement: true,
    },
    "judge.faithfulness": {
      reference: 0.9,
      candidate: 0.5,
      difference: -0.4,
      ci: { low: -0.5, high: 0.1 },
      regression: true,
    },
    "judge.relevance": { difference: null, not_comparable_reason: "judge" },
    "answer.correctness": { difference: 0, insufficient_data: true },
    "answer.language_match": { difference: 0 },
  },
};

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  api.download.mockReset();
  setAddress(`${RUN}/compare`);
  fake.reply({
    [RUN]: runDetail(),
    "/evaluations/runs": page([runRow(), OLD]),
    [REFERENCE]: { reference_run_id: null },
    [`${RUN}/comparison`]: REPORT,
    [`${RUN}/comparison/items`]: { items: [], next_after_question_id: null },
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<ComparePage runId="run-1" />, {
    session: testSession(role),
  });
const row = async (name: string) =>
  (await screen.findByText(name)).closest("tr") as HTMLElement;

describe("comparing two checks", () => {
  it("starts with the finished check before this one", async () => {
    show("viewer");
    expect(await screen.findByLabelText("Compare with")).toHaveValue("run-0");
    expect(screen.queryByRole("button", { name: /reference/ })).toBeNull();
  });

  it("prefers the reference of the set, and the one of the address", async () => {
    const other = runRow({ evaluation_run_id: "run-x", run_name: "Pinned" });
    fake.reply({
      "/evaluations/runs": page([runRow(), other, OLD]),
      [REFERENCE]: { reference_run_id: "run-x" },
    });
    show();
    const select = await screen.findByLabelText("Compare with");
    expect(select).toHaveValue("run-x");
    expect(
      screen.getByRole("option", { name: "Pinned (reference)" }),
    ).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "run-0" } });
    expect(currentAddress()).toBe(`${RUN}/compare?reference=run-0`);
    await waitFor(() =>
      expect(screen.getByLabelText("Compare with")).toHaveValue("run-0"),
    );
  });

  it("reads a reference that is older than the listed checks", async () => {
    fake.reply({
      [REFERENCE]: { reference_run_id: "ancient" },
      "/evaluations/runs/ancient": runDetail({
        evaluation_run_id: "ancient",
        config: {},
      }),
    });
    show();
    expect(
      await screen.findByRole("option", {
        name: /^Check of .* \(reference\)$/,
      }),
    ).toBeInTheDocument();
  });

  it("asks for a choice when nothing came before", async () => {
    fake.reply({
      "/evaluations/runs": page([
        runRow(),
        runRow({
          evaluation_run_id: "later",
          run_name: "Later",
          created_at: "2026-12-06T00:00:00Z",
        }),
      ]),
    });
    show();
    expect(await screen.findByLabelText("Compare with")).toHaveValue("");
    expect(
      screen.getByRole("option", { name: "Choose a check" }),
    ).toBeInTheDocument();
  });

  it("says when there is nothing to compare with", async () => {
    fake.reply({ "/evaluations/runs": page([runRow()]) });
    show();
    expect(
      await screen.findByText("Nothing to compare with yet"),
    ).toBeInTheDocument();
  });

  it("offers a second try when the check does not load", async () => {
    fake.reply({ [RUN]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [RUN]: runDetail() });
    fireEvent.click(retry);
    expect(await screen.findByLabelText("Compare with")).toBeInTheDocument();
  });

  it("makes the other check the reference, undoes it, and says why not", async () => {
    fake.reply({ [`PUT ${REFERENCE}`]: apiFailure(500, "Busy") });
    show();
    const pin = await screen.findByRole("button", {
      name: "Use as reference",
    });
    fireEvent.click(pin);
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({
      [`PUT ${REFERENCE}`]: {},
      [REFERENCE]: { reference_run_id: "run-0" },
    });
    fireEvent.click(pin);
    fireEvent.click(
      await screen.findByRole("button", { name: "Stop using as reference" }),
    );
    await waitFor(() =>
      expect(fake.callsTo(REFERENCE, "PUT").map((call) => call.json)).toEqual([
        { run_id: "run-0" },
        { run_id: "run-0" },
        { run_id: null },
      ]),
    );
  });
});

describe("two checks of the newer engine", () => {
  it("says which numbers changed for more than chance, worse first", async () => {
    show();
    expect(await row("True to the sources")).toHaveTextContent("Worse");
    const range = screen.getByTitle(
      "Between -50% and +10%, with 95% certainty",
    );
    expect(range).toHaveTextContent("-40%");
    expect(await row("Right source near the top")).toHaveTextContent("+20%");
    expect(await row("Answers the question")).toHaveTextContent(
      "Rated by another judge",
    );
    expect(await row("Correct answer")).toHaveTextContent("Too few questions");
    expect(await row("Right language")).toHaveTextContent("Same");
    const worse = await row("True to the sources");
    expect(worse.previousElementSibling).toBeNull();
    fireEvent.click(screen.getByText("2 settings differ"));
    expect(await row("top k")).toHaveTextContent("58");
    expect(await row("model name")).toHaveTextContent("--");
  });

  it("claims nothing when the questions were not the same", async () => {
    fake.reply({
      [`${RUN}/comparison`]: {
        comparable: false,
        fingerprint_differences: [],
        metrics: { "retrieval.mrr": { difference: 0.2, improvement: true } },
      },
    });
    show();
    expect(await row("Right source near the top")).toHaveTextContent(
      "Not comparable",
    );
    expect(
      screen.getByText(/used different versions of the questions/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/settings? differ/)).toBeNull();
  });

  it("shows the changed answers side by side, worse ones first", async () => {
    const item = (id: string, patch: object = {}) => ({
      question_id: id,
      question: `Question ${id}`,
      change: "regressed",
      reference_answer: "Thirty",
      candidate_answer: null,
      reference_answer_restricted: false,
      candidate_answer_restricted: false,
      ...patch,
    });
    fake.reply({
      [`${RUN}/comparison/items`]: ({ query }: FakeCall) =>
        query.change === "fixed"
          ? {
              items: [
                item("c", { change: "fixed" }),
                item("d", {
                  change: "fixed",
                  question: null,
                  candidate_answer: "Sixty",
                }),
              ],
              next_after_question_id: null,
            }
          : query.after_question_id
            ? {
                items: [item("b", { candidate_answer_restricted: true })],
                next_after_question_id: null,
              }
            : { items: [item("a")], next_after_question_id: "a" },
    });
    show();
    expect(await row("Question a")).toHaveTextContent("ThirtyNo answer");
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    expect(await row("Question b")).toHaveTextContent("Hidden");
    fireEvent.change(screen.getByRole("combobox", { name: "Result" }), {
      target: { value: "fixed" },
    });
    expect(await row("Question c")).toHaveTextContent("Better");
    // A question that was deleted since keeps its answers.
    expect(screen.getByText("Sixty").closest("tr")).toHaveTextContent(
      "-BetterThirtySixty",
    );
    expect(currentAddress()).toContain("show=fixed");
  });

  it("says when no question changed", async () => {
    show();
    expect(
      await screen.findByText("No question got worse"),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Result" }), {
      target: { value: "fixed" },
    });
    expect(
      await screen.findByText("No question got better"),
    ).toBeInTheDocument();
  });

  it("compares the chosen setup", async () => {
    fake.reply({
      [RUN]: runDetail({
        config: { comparison_targets: [{ label: "Small" }, {}] },
      }),
    });
    show();
    fireEvent.change(await screen.findByLabelText("Setup"), {
      target: { value: "1" },
    });
    await waitFor(() =>
      expect(fake.callsTo(`${RUN}/comparison`).at(-1)?.query).toMatchObject({
        reference_run_id: "run-0",
        target_index: "1",
      }),
    );
  });

  it("offers a second try for numbers and questions", async () => {
    fake.reply({ [`${RUN}/comparison`]: apiFailure(500) });
    show();
    let retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({
      [`${RUN}/comparison`]: REPORT,
      [`${RUN}/comparison/items`]: apiFailure(500),
    });
    fireEvent.click(retry);
    await row("True to the sources");
    retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [`${RUN}/comparison/items`]: { items: [] } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No question got worse"),
    ).toBeInTheDocument();
  });
});

describe("a check of the earlier engine", () => {
  const result = (patch: object) => runResult(patch as never);
  beforeEach(() => {
    fake.reply({
      [RUN]: runDetail({ engine: "v1" }),
      "/evaluations/compare": {
        regression_count: 1,
        improvement_count: 1,
        total_cases: 3,
        metric_deltas: [
          {
            metric: "overall_score",
            run_a_value: 0.5,
            run_b_value: 0.4,
            delta: -0.1,
            is_regression: true,
          },
          {
            metric: "not_found_rate",
            run_a_value: 0.5,
            run_b_value: 0.4,
            delta: -0.1,
            is_improvement: true,
          },
          { metric: "faithfulness_score" },
        ],
        cases: [
          {
            evaluation_question_id: "same",
            question: "Same?",
            run_a: null,
            run_b: result({ status: "failed" }),
          },
          {
            evaluation_question_id: "better",
            question: "Better?",
            improvement: true,
            run_a: result({ retrieval_score: 0.2 }),
            run_b: result({ retrieval_score: 0.8 }),
          },
          {
            evaluation_question_id: "worse",
            question: "Worse?",
            regression: true,
            run_a: result({ retrieval_score: 0.8 }),
            run_b: result({ retrieval_score: 0.2 }),
          },
        ],
      },
    });
  });

  it("shows questions and numbers, worse ones first", async () => {
    show();
    expect(await row("Worse?")).toHaveTextContent("80%20%");
    expect((await row("Worse?")).previousElementSibling).toBeNull();
    expect(await row("Same?")).toHaveTextContent("Not askedError");
    expect(
      screen.getByText("1 worse, 1 better, 3 in total"),
    ).toBeInTheDocument();
    expect(await row("Questions without an answer")).toHaveTextContent(
      "Better",
    );
    expect(await row("True to the sources")).toHaveTextContent("Same");
    fireEvent.change(screen.getByRole("combobox", { name: "Result" }), {
      target: { value: "better" },
    });
    await waitFor(() => expect(screen.queryByText("Worse?")).toBeNull());
    expect(currentAddress()).toContain("show=better");
    // The older check is the first of the two.
    expect(fake.callsTo("/evaluations/compare")[0].query).toMatchObject({
      run_a: "run-0",
      run_b: "run-1",
    });
  });

  it("exports the comparison, and says why not", async () => {
    fake.reply({ "/evaluations/compare/export": new Blob(["x"]) });
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Export as CSV" }),
    );
    await waitFor(() => expect(api.download).toHaveBeenCalled());
    expect(api.download.mock.calls[0][1]).toBe("comparison-run-0-run-1.csv");
    fake.reply({ "/evaluations/compare/export": apiFailure(500, "Busy") });
    fireEvent.click(screen.getByRole("button", { name: "Export as JSON" }));
    expect(await screen.findByText("Busy")).toBeInTheDocument();
  });

  it("offers a second try, and shows an empty comparison", async () => {
    fake.reply({ "/evaluations/compare": apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({
      "/evaluations/compare": {
        regression_count: 0,
        improvement_count: 0,
        total_cases: 0,
        metric_deltas: [],
        cases: [],
      },
    });
    fireEvent.click(retry);
    expect(await screen.findByText("No questions to show")).toBeInTheDocument();
    expect(screen.getByText("No numbers to compare")).toBeInTheDocument();
  });
});
