/**
 * Regressions of the third review. The real API clients run; only the transport is faked,
 * so the parameters asserted here are the ones that leave the browser.
 */

import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EvaluationCasesSection } from "@/components/evaluations/evaluation-run-detail";
import { listChangedItems } from "@/lib/api/evaluation-runs";
import { renderWithProviders } from "@/test/render";

import { ComparePage } from "./ComparePage";
import { RunPage } from "./RunPage";
import { RunsPage } from "./RunsPage";
import { StartRunDialog } from "./StartRunDialog";
import {
  apiError,
  OTHER_ID,
  RUN_ID,
  runDetail,
  runItem,
  session,
  SET_ID,
} from "./test-support";

const http = vi.hoisted(() => ({ apiRequest: vi.fn() }));
const auth = vi.hoisted(() => ({ useAuthSession: vi.fn() }));

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  ...http,
}));
vi.mock("@/lib/use-auth-session", () => auth);
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

type Options = { query?: Record<string, unknown>; json?: unknown };
type Answer = (path: string, options: Options) => unknown;

const sets = {
  items: [
    { evaluation_set_id: SET_ID, name: "Set A", question_count: 1 },
    { evaluation_set_id: OTHER_ID, name: "Set B", question_count: 1 },
  ],
  total: 2,
};

/** ``own`` answers first; ``undefined`` falls back to the shared fixtures. */
function serve(own: Answer = () => undefined) {
  http.apiRequest.mockImplementation(
    async (path: string, options: Options = {}) => {
      const answer = own(path, options);
      if (answer !== undefined) return answer;
      if (path === "/evaluation-sets") return sets;
      if (path.endsWith("/validate"))
        return { is_valid: true, issue_count: 0, issues: [] };
      if (path.endsWith("/versions")) {
        const number = path.includes(SET_ID) ? 3 : 1;
        return { items: [{ version_id: path, version_number: number }] };
      }
      if (path.endsWith("/reference-run"))
        return { reference_run_id: OTHER_ID };
      if (path === "/evaluations/runs") return { items: [], total: 0 };
      if (path.endsWith("/comparison"))
        return { comparable: true, fingerprint_differences: [], metrics: {} };
      if (path.endsWith("/items")) return { items: [], next_cursor: null };
      if (path === `/evaluations/runs/${RUN_ID}`) return runDetail();
      return { items: [], total: 0, profiles: [] };
    },
  );
}

const calls = (suffix: string) =>
  http.apiRequest.mock.calls.filter(([path]) =>
    String(path).endsWith(suffix),
  ) as [string, Options][];

beforeEach(() => {
  vi.clearAllMocks();
  auth.useAuthSession.mockReturnValue(session("owner"));
  serve();
});

afterEach(() => {
  vi.useRealTimers();
});

const changed = (id: string, question: string) => ({
  question_id: id,
  question,
  change: "regressed",
});

describe("changed questions", () => {
  it("pages and filters with the server's parameter names", async () => {
    serve((path, { query }) => {
      if (!path.endsWith("/comparison/items")) return undefined;
      const second = query?.after_question_id === "q1";
      return {
        items: [second ? changed("q2", "Two") : changed("q1", "One")],
        next_after_question_id: second ? null : "q1",
      };
    });
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    await screen.findByText("One");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Two")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Kind of change"), {
      target: { value: "fixed" },
    });
    await waitFor(() =>
      expect(calls("/comparison/items").at(-1)![1].query).toEqual(
        expect.objectContaining({ change: "fixed", target_index: 0 }),
      ),
    );
  });

  it("refuses an unknown parameter at compile time", async () => {
    const wrong = { reference_run_id: OTHER_ID, after: "q1" };
    // @ts-expect-error the endpoint has no "after"
    await listChangedItems(RUN_ID, wrong);
  });
});

describe("comparison", () => {
  it("offers a pinned reference that is not among the listed runs", async () => {
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    const select = await screen.findByLabelText<HTMLSelectElement>("Reference");
    await waitFor(() => expect(select.value).toBe(OTHER_ID));
  });

  it("never compares a run with itself", async () => {
    serve((path) =>
      path.endsWith("/reference-run")
        ? { reference_run_id: RUN_ID }
        : undefined,
    );
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    expect(
      await screen.findByText(/is the pinned reference/),
    ).toBeInTheDocument();
    expect(calls("/comparison")).toHaveLength(0);
  });

  it("compares the chosen target and gives no verdict when not comparable", async () => {
    serve((path) => {
      if (path === `/evaluations/runs/${RUN_ID}`)
        return runDetail({
          config: { comparison_targets: [{ label: "Small" }, {}] },
        });
      if (!path.endsWith("/comparison")) return undefined;
      return {
        comparable: false,
        fingerprint_differences: [],
        metrics: { m: { n: 12, difference: -0.5, regression: true } },
      };
    });
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    await screen.findByText("m");
    expect(screen.queryByText("Regression")).toBeNull();
    fireEvent.change(screen.getByLabelText("Target"), {
      target: { value: "1" },
    });
    await waitFor(() =>
      expect(calls("/comparison").at(-1)![1].query).toEqual(
        expect.objectContaining({ target_index: 1 }),
      ),
    );
    await waitFor(() =>
      expect(calls("/comparison/items").at(-1)![1].query).toEqual(
        expect.objectContaining({ target_index: 1 }),
      ),
    );
  });

  it("shows why the reference could not be loaded", async () => {
    serve((path) => {
      if (path.endsWith("/reference-run")) throw apiError(500);
      return undefined;
    });
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("run page", () => {
  it("offers a retry when only skipped items remain", async () => {
    serve((path) =>
      path === `/evaluations/runs/${RUN_ID}`
        ? runDetail({
            status: "failed",
            progress: {
              items_total: 4,
              items_done: 1,
              items_errored: 0,
              items_retryable: 3,
              targets: [],
            },
          })
        : undefined,
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(
      await screen.findByRole("button", { name: "Retry errored items" }),
    ).toBeInTheDocument();
  });

  it("keeps the whole earlier view, with paging, for a single task run", async () => {
    serve((path) =>
      path === `/evaluations/runs/${RUN_ID}`
        ? runDetail({
            engine: "v1",
            progress: null,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
            results: {
              total: 45,
              limit: 20,
              offset: 0,
              items: [
                {
                  evaluation_result_id: "r1",
                  evaluation_question_id: "q1",
                  question: "Old question",
                  status: "completed",
                  answer_restricted: true,
                },
              ],
            },
          })
        : undefined,
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    expect(await screen.findByText("Old question")).toBeInTheDocument();
    expect(screen.getByText(/Actual:.*cannot see/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(calls(RUN_ID).at(-1)![1].query).toEqual(
        expect.objectContaining({ offset: 20 }),
      ),
    );
  });

  it("closes an opened question", async () => {
    serve((path) =>
      path.endsWith("/items")
        ? { items: [runItem()], next_cursor: null }
        : undefined,
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    const row = await screen.findByRole("button", { name: "What is it?" });
    const panel = () => screen.queryByRole("region", { name: "Item details" });
    fireEvent.click(row);
    fireEvent.click(within(panel()!).getByRole("button", { name: "Close" }));
    expect(panel()).toBeNull();
    fireEvent.click(row);
    fireEvent.click(row);
    expect(panel()).toBeNull();
  });
});

const wait = async (ms: number) => {
  await act(() => vi.advanceTimersByTimeAsync(ms));
};

describe("polling", () => {
  const listed = (status: string) => ({
    items: [
      {
        evaluation_run_id: RUN_ID,
        evaluation_set_id: SET_ID,
        status,
        created_at: "2026-01-01T00:00:00Z",
      },
    ],
    total: 1,
  });

  it.each([
    ["completed", false],
    ["running", true],
  ])("polls a list with a %s run: %s", async (status, polls) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve((path) =>
      path === "/evaluations/runs" ? listed(status) : undefined,
    );
    renderWithProviders(<RunsPage />);
    await screen.findByRole("link", { name: "11111111" });
    await wait(20_000);
    expect(calls("/evaluations/runs").length > 1).toBe(polls);
  });

  it("stops polling the list after an error", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let count = 0;
    serve((path) => {
      if (path !== "/evaluations/runs") return undefined;
      count += 1;
      if (count > 1) throw apiError(403);
      return listed("running");
    });
    renderWithProviders(<RunsPage />);
    await screen.findByRole("link", { name: "11111111" });
    await wait(60_000);
    expect(count).toBe(2);
  });

  it("never polls items with the changed filter", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve((path) =>
      path === `/evaluations/runs/${RUN_ID}`
        ? runDetail({ status: "running" })
        : undefined,
    );
    renderWithProviders(<RunPage runId={RUN_ID} />);
    fireEvent.change(
      await screen.findByLabelText("Changed against the reference"),
      { target: { value: "any" } },
    );
    await wait(1_000);
    const before = calls("/items").length;
    await wait(30_000);
    expect(calls("/items")).toHaveLength(before);
  });
});

describe("start dialog", () => {
  const dataset = () => screen.getByLabelText(/^Dataset(?! version)/);

  it("forgets the version and the estimate of the previous dataset", async () => {
    serve((path) =>
      path === "/evaluations/run"
        ? { items: 77, questions: 77, engine_v2: true, within_item_limit: true }
        : undefined,
    );
    renderWithProviders(
      <StartRunDialog onClose={() => {}} onStarted={() => {}} />,
    );
    await screen.findByRole("option", { name: "Set A" });
    fireEvent.change(dataset(), { target: { value: SET_ID } });
    await screen.findByRole("option", { name: "3" });
    fireEvent.change(screen.getByLabelText(/^Dataset version/), {
      target: { value: "3" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Estimate" }));
    await screen.findByText("77 items from 77 questions");
    fireEvent.change(dataset(), { target: { value: OTHER_ID } });
    await waitFor(() =>
      expect(screen.queryByText("77 items from 77 questions")).toBeNull(),
    );
    await screen.findByRole("option", { name: "1" });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(calls("/evaluations/run")).toHaveLength(2));
    expect(calls("/evaluations/run")[1][1].json).toEqual({
      evaluation_set_id: OTHER_ID,
      config: { rerank: true },
    });
  });

  it("takes whole numbers of trials only", async () => {
    renderWithProviders(
      <StartRunDialog onClose={() => {}} onStarted={() => {}} />,
    );
    await screen.findByRole("option", { name: "Set A" });
    fireEvent.change(dataset(), { target: { value: SET_ID } });
    fireEvent.change(screen.getByLabelText(/^Trials/), {
      target: { value: "1.5" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(await screen.findByText("Enter a whole number")).toBeInTheDocument();
    expect(calls("/evaluations/run")).toHaveLength(0);
  });
});

describe("earlier views", () => {
  it("say restricted, not unavailable", () => {
    renderWithProviders(
      <EvaluationCasesSection
        rows={[
          {
            result: {
              evaluation_result_id: "a",
              question: "q",
              status: "completed",
              answer_restricted: true,
            },
            citations: [],
          } as never,
        ]}
        filters={{ query: "", status: "all", sortBy: "created_desc" }}
        onFilterChange={() => {}}
      />,
    );
    expect(screen.getByText(/Actual:.*cannot see/)).toBeInTheDocument();
  });
});
