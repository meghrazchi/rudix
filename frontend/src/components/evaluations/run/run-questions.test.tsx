import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  passedOf,
  rowOfItem,
  rowOfResult,
  worstFirst,
} from "@/components/evaluations/run/question-row";
import { RunQuestions } from "@/components/evaluations/run/RunQuestions";
import type { RunDetail } from "@/lib/api/evaluation-runs";
import type { AppRole } from "@/lib/auth-session";
import { page, runDetail, runItem, runResult } from "@/test/evaluations";
import { apiFailure, createFakeApi, type FakeCall } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({
  request: vi.fn(),
  poll: { decide: (_query: object): number | false => false },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: (decide: (query: object) => number | false) => {
    api.poll.decide = decide;
    return false;
  },
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();
const RUN = "/evaluations/runs/run-1";
const ITEMS = `${RUN}/items`;
const metrics = (metrics_v2: object) => ({ metrics_v2 });

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress(RUN);
});

const show = (run: Partial<RunDetail> = {}, role: AppRole = "admin") =>
  renderWithProviders(<RunQuestions run={runDetail(run)} />, {
    session: testSession(role),
  });
const names = () =>
  screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => row.querySelector("bdi")?.textContent);

describe("how one question went", () => {
  it("follows the pass rule of the server, and claims nothing without it", () => {
    expect(passedOf({})).toBeNull();
    const cases: [object, boolean][] = [
      [{ refusal: { refused: true, expected_refuse: false } }, false],
      [{ refusal: { refused: true, expected_refuse: true } }, true],
      [{ answer: { forbidden_content_violation: 1 } }, false],
      [{ answer: { forbidden_content_violation: 0, correctness: 0.4 } }, false],
      [{ judge: { correctness: 0.5 }, answer: { correctness: 0 } }, true],
      [{ retrieval: { hit_rate_at_k: 0 } }, false],
      [{ retrieval: { mrr: 0 } }, true],
    ];
    for (const [value, expected] of cases) {
      expect(passedOf(metrics(value))).toBe(expected);
    }
  });

  it("reads results of both engines", () => {
    expect(
      rowOfResult(runResult({ status: "failed", failure_reason: "Timeout" })),
    ).toMatchObject({ state: "error", problem: "Timeout", score: null });
    expect(
      rowOfResult(
        runResult({
          retrieval_score: 1,
          faithfulness_score: 0.5,
          generated_answer: null,
          latency_ms: 900,
        }),
      ),
    ).toMatchObject({
      state: "checked",
      score: 0.75,
      answer: "",
      durationMs: 900,
    });
    const states = ["pending", "running", "errored", "skipped"].map(
      (status) => rowOfItem(runItem({ status } as never)).state,
    );
    expect(states).toEqual(["waiting", "running", "error", "skipped"]);
    const scored = (value: object) =>
      rowOfItem(runItem({ result: { details: metrics(value) } } as never))
        .state;
    expect(scored({ judge: { correctness: 1 } })).toBe("passed");
    expect(scored({ judge: { correctness: 0 } })).toBe("failed");
    expect(scored({})).toBe("checked");
  });

  it("puts problems first, then the lowest scores", () => {
    const row = (id: string, state: string, score: number | null) =>
      ({ id, state, score }) as never;
    expect(
      worstFirst([
        row("good", "passed", 0.1),
        row("none", "failed", null),
        row("low", "failed", 0.2),
        row("lower", "failed", 0.1),
        row("none2", "failed", null),
        row("broken", "error", 1),
      ]).map((entry) => entry.id),
    ).toEqual(["broken", "lower", "low", "none", "none2", "good"]);
  });
});

describe("questions of a check of the newer engine", () => {
  const LIST = [
    runItem({
      question: "Fine?",
      result: {
        generated_answer: "Yes",
        retrieval_score: 0.9,
        details: metrics({ judge: { correctness: 1 } }),
      },
      duration_ms: 1200,
    } as never),
    runItem({
      item_id: "item-2",
      question: "Broken?",
      status: "errored",
      error_code: "provider_timeout",
    } as never),
  ];

  it("shows the ones that went wrong first, and filters by result", async () => {
    fake.reply({ [ITEMS]: { items: LIST, next_cursor: null } });
    show();
    await screen.findByText("Broken?");
    expect(names()).toEqual(["Broken?", "Fine?"]);
    fireEvent.change(screen.getByRole("combobox", { name: "Result" }), {
      target: { value: "passed" },
    });
    await waitFor(() => expect(names()).toEqual(["Fine?"]));
    expect(currentAddress()).toContain("show=passed");
  });

  it("keeps a filter of the address that nothing matches yet", async () => {
    setAddress(`${RUN}?show=running`);
    fake.reply({ [ITEMS]: { items: LIST } });
    show();
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Result" })).toHaveValue(
      "running",
    );
  });

  it("lets the server find changed questions and tags", async () => {
    fake.reply({ [ITEMS]: { items: LIST, next_cursor: null } });
    show({ status: "completed" });
    await screen.findByText("Broken?");
    fireEvent.change(
      screen.getByRole("combobox", { name: "Against the reference" }),
      { target: { value: "regressed" } },
    );
    await waitFor(() =>
      expect(fake.callsTo(ITEMS).at(-1)?.query).toMatchObject({
        changed: "regressed",
      }),
    );
    fireEvent.change(screen.getByLabelText("Show one tag"), {
      target: { value: "hr" },
    });
    await waitFor(() =>
      expect(fake.callsTo(ITEMS).at(-1)?.query).toMatchObject({
        changed: "regressed",
        tag: "hr",
      }),
    );
  });

  it("loads more, and says that only loaded questions are sorted", async () => {
    fake.reply({
      [ITEMS]: ({ query }: FakeCall) =>
        query.cursor
          ? { items: [LIST[1]], next_cursor: null }
          : { items: [LIST[0]], next_cursor: "next" },
    });
    show();
    await screen.findByText("Fine?");
    expect(screen.getByText(/The worst ones are first/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    await waitFor(() => expect(names()).toEqual(["Broken?", "Fine?"]));
    expect(screen.queryByText(/The worst ones are first/)).toBeNull();
  });

  it("offers a second try, and explains an empty list", async () => {
    fake.reply({ [ITEMS]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [ITEMS]: { items: [], next_cursor: null } });
    fireEvent.click(retry);
    expect(await screen.findByText("No questions to show")).toBeInTheDocument();
  });

  it("asks again while the check works, not for changed questions", async () => {
    fake.reply({ [ITEMS]: { items: LIST } });
    const view = show({ status: "running" });
    await screen.findByText("Broken?");
    const state = (status: string) => api.poll.decide({ state: { status } });
    expect(state("success")).toBe(5000);
    expect(state("error")).toBe(false);
    view.unmount();
    setAddress(`${RUN}?changed=fixed`);
    show({ status: "running" });
    await screen.findByText("Broken?");
    expect(state("success")).toBe(false);
  });
});

describe("questions of a check of the earlier engine", () => {
  it("reads page after page from the check itself and searches them", async () => {
    fake.reply({
      [RUN]: ({ query }: FakeCall) =>
        runDetail({
          results: page(
            query.offset === "0"
              ? [runResult()]
              : [
                  runResult({
                    evaluation_result_id: "result-2",
                    question: "Who signs?",
                  }),
                ],
            2,
          ) as never,
        }),
    });
    show({ engine: "v1" });
    await screen.findByText("How many days off?");
    expect(
      screen.queryByRole("combobox", { name: "Against the reference" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /more/i }));
    await screen.findByText("Who signs?");
    fireEvent.change(screen.getByLabelText("Search questions"), {
      target: { value: "who" },
    });
    expect(names()).toEqual(["Who signs?"]);
    expect(currentAddress()).toContain("q=who");
  });
});

describe("one question of a check", () => {
  const open = async (
    item: object,
    run: Partial<RunDetail> = {},
    role: AppRole = "admin",
  ) => {
    fake.reply({ [ITEMS]: { items: [runItem(item as never)] } });
    show(run, role);
    fireEvent.click(await screen.findByText("How many days off?"));
    return screen.findByRole("dialog");
  };

  it("shows answer, sources, the judge and corrections", async () => {
    const drawer = await open({
      attempt: 2,
      reviews: [
        {
          metric: "faithfulness",
          override_score: 1,
          judge_score: 0.5,
          reason: "It is on page 4",
        },
      ],
      result: {
        generated_answer: "30 days",
        retrieval_score: 1,
        details: {
          citations: [
            {
              document_id: "d 1",
              chunk_id: "c1",
              filename: "rules.pdf",
              page_number: 4,
              text_snippet: "Thirty days.",
            },
            { filename: "" },
          ],
          selected_chunks: [{ document_id: "d2", filename: "used.pdf" }],
          retrieved_chunks: [{ filename: "found.pdf" }],
          judge: {
            metrics: {
              faithfulness: {
                score: 0.5,
                rationale: "Half of it is there",
                claims: [
                  { claim: "30 days", supported: true },
                  { claim: "for all", supported: false },
                ],
              },
              relevance: { error: "invalid_json" },
            },
          },
        },
      },
    });
    const inside = within(drawer);
    expect(inside.getByText("30 days")).toBeInTheDocument();
    expect(
      inside.getByRole("link", { name: "rules.pdf, page 4" }),
    ).toHaveAttribute("href", "/documents/d%201?chunk_id=c1");
    expect(inside.getByText("Document")).toBeInTheDocument();
    expect(inside.getByText("Half of it is there")).toBeInTheDocument();
    expect(inside.getByText(/In the sources: 30 days/)).toBeInTheDocument();
    expect(inside.getByText(/Not in the sources: for all/)).toBeInTheDocument();
    expect(inside.getByText("invalid_json")).toBeInTheDocument();
    expect(
      inside.getByText(/True to the sources: 100% instead of 50%/),
    ).toBeInTheDocument();
    expect(inside.getByText("Attempts")).toBeInTheDocument();
    fireEvent.click(inside.getByText("1 passage used"));
    expect(await inside.findByText("used.pdf")).toBeInTheDocument();
    fireEvent.click(inside.getByText("1 passage found"));
    expect(await inside.findByText("found.pdf")).toBeInTheDocument();
    fireEvent.click(inside.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("hides what a person may not see", async () => {
    const drawer = await open({
      answer_restricted: true,
      result: {
        details: {
          judge: {
            metrics: { faithfulness: { score: 1, rationale: "Secret" } },
          },
        },
      },
    });
    expect(drawer).toHaveTextContent("documents you cannot open");
    expect(drawer).not.toHaveTextContent("Secret");
    expect(within(drawer).queryByText("Correct the judge")).toBeNull();
  });

  it("says what went wrong, and offers no correction for it", async () => {
    const drawer = await open({
      status: "errored",
      error_code: "provider_timeout",
    });
    expect(drawer).toHaveTextContent("provider_timeout");
    expect(drawer).toHaveTextContent("No answer");
    expect(within(drawer).queryByText("Correct the judge")).toBeNull();
  });

  it("corrects the judge with a reason", async () => {
    const REVIEW = `${ITEMS}/item-1/review`;
    fake.reply({ [`POST ${REVIEW}`]: apiFailure(500, "Busy") });
    const drawer = await open({ result: { generated_answer: "30 days" } });
    const inside = within(drawer);
    fireEvent.click(inside.getByText("Correct the judge"));
    const save = await inside.findByRole("button", { name: "Save score" });
    fireEvent.click(save);
    expect(
      await inside.findByText("Enter a number from 0 to 100."),
    ).toBeInTheDocument();
    expect(inside.getByText("Say why.")).toBeInTheDocument();
    fireEvent.change(inside.getByLabelText("What is rated"), {
      target: { value: "correctness" },
    });
    fireEvent.change(inside.getByLabelText("Your score (0 to 100%)"), {
      target: { value: "80" },
    });
    fireEvent.change(inside.getByLabelText("Reason"), {
      target: { value: "Close enough" },
    });
    fireEvent.click(save);
    expect(await inside.findByText("Busy")).toBeInTheDocument();
    fake.reply({ [`POST ${REVIEW}`]: {} });
    await act(async () => fireEvent.click(save));
    expect(await inside.findByText("Saved")).toBeInTheDocument();
    expect(fake.callsTo(REVIEW, "POST")[0].json).toEqual({
      metric: "correctness",
      score: 0.8,
      reason: "Close enough",
    });
  });
});
