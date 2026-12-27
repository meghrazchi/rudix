import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentPicker } from "@/components/evaluations/shared/DocumentPicker";
import { LastChecked } from "@/components/evaluations/shared/LastChecked";
import { isPercentText } from "@/components/evaluations/shared/judge";
import {
  useMetricName,
  useMetricValue,
  useMoneyText,
  useSecondsText,
} from "@/components/evaluations/shared/metrics";
import {
  overallScore,
  resultsBySet,
} from "@/components/evaluations/shared/recent-results";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import {
  readPage,
  useUrlState,
} from "@/components/evaluations/shared/use-url-state";
import { loadQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import {
  Change,
  RunState,
  useScoreText,
} from "@/components/evaluations/shared/words";
import { codedError, page, questionSet, runRow } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));

const fake = createFakeApi();

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  setAddress("/evaluations");
});

/** Shows what a hook returns. */
function Show({ use }: { use: () => string }) {
  return <p data-testid="out">{use()}</p>;
}
const shown = () => screen.getByTestId("out").textContent;

describe("last result of a set", () => {
  it("reads the score only from a number", () => {
    expect(overallScore({ summary: { overall_score: 0.5 } })).toBe(0.5);
    expect(overallScore({ summary: null })).toBeNull();
    expect(overallScore({ summary: { overall_score: NaN } })).toBeNull();
  });

  it("compares the newest finished check with the scored one before it", () => {
    const results = resultsBySet([
      runRow({ evaluation_run_id: "r6", status: "running" }),
      runRow({ evaluation_run_id: "r5", status: "queued" }),
      runRow({ evaluation_run_id: "r4", summary: { overall_score: 0.9 } }),
      runRow({ evaluation_run_id: "r3", status: "failed", summary: null }),
      runRow({ evaluation_run_id: "r2", summary: { overall_score: 0.7 } }),
      runRow({ evaluation_run_id: "r1", summary: { overall_score: 0.1 } }),
      runRow({ evaluation_set_id: "other", summary: null }),
      runRow({ evaluation_set_id: "other" }),
    ]);
    const first = results.get("set-1");
    expect(first?.runningId).toBe("r6");
    expect(first?.last?.evaluation_run_id).toBe("r4");
    expect(first?.score).toBe(0.9);
    expect(first?.change).toBeCloseTo(0.2);
    // Without a score of its own there is nothing to compare.
    expect(results.get("other")).toMatchObject({ score: null, change: null });
  });

  it("says when, or honestly why not", () => {
    const show = (
      patch: object,
      query: object = { isError: false, isPending: false },
      complete = true,
    ) => {
      const results = new Map([["set-1", patch]]);
      const { container, unmount } = renderWithProviders(
        <LastChecked
          setId="set-1"
          recent={{ query, results, complete } as never}
        />,
      );
      const text = container.textContent;
      unmount();
      return text;
    };
    expect(show({ runningId: "r" })).toBe("Checking now");
    expect(show({ last: runRow() })).toContain("ago");
    expect(show({ last: runRow({ completed_at: null }) })).toContain("ago");
    expect(show({})).toBe("Not checked yet");
    expect(show({}, undefined, false)).toBe("Not among the recent checks");
    expect(show({}, { isPending: true })).toBe("...");
    expect(show({}, { isError: true })).toBe("Could not be loaded");
  });
});

describe("words and numbers", () => {
  it("shows the change only between two scores", () => {
    renderWithProviders(
      <>
        <Change value={null} />
        <Change value={0.04} />
        <Change value={-0.01} />
        <Change value={0.001} />
      </>,
    );
    expect(screen.getByText("-")).toBeInTheDocument();
    expect(screen.getByText("4 points better")).toBeInTheDocument();
    expect(screen.getByText("1 point worse")).toBeInTheDocument();
    expect(screen.getByText("No change")).toBeInTheDocument();
  });

  it("names the state of a check, and how it ended", () => {
    renderWithProviders(
      <>
        <RunState status="failed" />
        <RunState status="completed" outcome="succeeded" />
        <RunState status="completed" outcome="budget_exceeded" />
      </>,
    );
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Done")).toBeInTheDocument();
    expect(screen.getByText("Stopped at the cost limit")).toBeInTheDocument();
  });

  it("writes scores, money and time, and a dash without a number", () => {
    renderWithProviders(
      <Show
        use={() => {
          const score = useScoreText();
          const money = useMoneyText();
          const seconds = useSecondsText();
          return [
            score(0.834),
            score(undefined),
            score(NaN),
            money(1.5),
            money(null),
            seconds(1500),
            seconds(null),
          ].join("|");
        }}
      />,
    );
    expect(shown()).toBe("83%|-|-|$1.50|-|1.5 sec|-");
  });

  it("names a number of the server and writes it in its own unit", () => {
    renderWithProviders(
      <Show
        use={() => {
          const name = useMetricName();
          const value = useMetricValue();
          return [
            name("retrieval.hit_rate_at_k"),
            name("citation_accuracy_score_min"),
            name("brand_new_metric"),
            value("latency_ms_average", 2000),
            value("cost_usd_total", 0.0123),
            value("chunk_count", 1200),
            value("mrr", 0.5),
            value("mrr", "x"),
            value("mrr", Infinity),
          ].join("|");
        }}
      />,
    );
    expect(shown()).toBe(
      "Right source found|Correct citations|brand new metric|2 sec|$0.0123|1,200|50%|-|-",
    );
  });

  it("accepts a percentage or nothing", () => {
    expect(["", "0", "100", "101", "-1", "x"].map(isPercentText)).toEqual([
      true,
      true,
      true,
      false,
      false,
      false,
    ]);
  });

  it("says a known reason in words, any other as the server did", () => {
    renderWithProviders(
      <Show
        use={() => {
          const text = useErrorText();
          return [
            text(null),
            text(codedError("run_not_finished")),
            text(new Error("Broken")),
            text(apiFailure(500, "Out of order")),
          ].join("|");
        }}
      />,
    );
    expect(shown()).toContain("|The check is not finished yet.|");
    expect(shown()).toContain("Out of order");
  });
});

describe("address of a list", () => {
  function Filter() {
    const { read, write } = useUrlState();
    return (
      <>
        <p data-testid="out">{read("a")}</p>
        <button onClick={() => write({ a: "1", b: "2" })}>set</button>
        <button onClick={() => write({ a: null, b: "" })}>clear</button>
      </>
    );
  }

  it("keeps what is set and drops what is empty", () => {
    render(<Filter />);
    fireEvent.click(screen.getByText("set"));
    expect(currentAddress()).toBe("/evaluations?a=1&b=2");
    expect(shown()).toBe("1");
    fireEvent.click(screen.getByText("clear"));
    expect(currentAddress()).toBe("/evaluations");
  });

  it("reads a page number, else the first page", () => {
    expect([null, "3", "0", "x", "1.5"].map(readPage)).toEqual([1, 3, 1, 1, 1]);
  });
});

describe("all question sets", () => {
  it("reads page after page, and stops when the server has no more", async () => {
    fake.reply({
      "/evaluation-sets": ({ query }: { query: { offset: string } }) =>
        query.offset === "0"
          ? page([questionSet()], 3)
          : query.offset === "1"
            ? page([questionSet({ evaluation_set_id: "set-2" })], 3)
            : page([], 3),
    });
    const all = await loadQuestionSets();
    expect(all.items.map((set) => set.evaluation_set_id)).toEqual([
      "set-1",
      "set-2",
    ]);
    expect(fake.callsTo("/evaluation-sets")).toHaveLength(3);
  });
});

describe("document picker", () => {
  const found = {
    items: [
      { document_id: "d1", filename: "a.pdf" },
      { document_id: "d2", filename: "b.pdf" },
    ],
    total: 2,
  };

  async function type(text: string) {
    fireEvent.change(screen.getByLabelText("Documents"), {
      target: { value: text },
    });
    await act(async () => {
      await new Promise((done) => setTimeout(done, 320));
    });
  }

  it("asks the server only after typing, and adds and removes by name", async () => {
    fake.reply({ "/documents": found });
    const onChange = vi.fn();
    const chosen = [{ id: "d1", name: "a.pdf" }];
    renderWithProviders(
      <DocumentPicker
        label="Documents"
        value={chosen}
        max={2}
        onChange={onChange}
      />,
    );
    expect(fake.calls).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Remove a.pdf" }));
    expect(onChange).toHaveBeenLastCalledWith([]);
    await type("pdf");
    fireEvent.click(await screen.findByRole("checkbox", { name: "b.pdf" }));
    expect(onChange).toHaveBeenLastCalledWith([
      ...chosen,
      { id: "d2", name: "b.pdf" },
    ]);
    fireEvent.click(screen.getByRole("checkbox", { name: "a.pdf" }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it("replaces the only document, and stops at the limit of several", async () => {
    fake.reply({ "/documents": found });
    const onChange = vi.fn();
    const picker = (max: number, value: { id: string; name: string }[]) => (
      <DocumentPicker
        label="Documents"
        value={value}
        max={max}
        onChange={onChange}
      />
    );
    const one = [{ id: "d1", name: "a.pdf" }];
    const view = renderWithProviders(picker(1, one));
    await type("pdf");
    fireEvent.click(await screen.findByRole("checkbox", { name: "b.pdf" }));
    expect(onChange).toHaveBeenLastCalledWith([{ id: "d2", name: "b.pdf" }]);
    view.rerender(picker(2, [...one, { id: "x", name: "x.pdf" }]));
    expect(screen.getByRole("checkbox", { name: "b.pdf" })).toBeDisabled();
  });

  it("offers a second try when the search fails", async () => {
    fake.reply({ "/documents": apiFailure(500) });
    renderWithProviders(
      <DocumentPicker
        label="Documents"
        value={[]}
        max={2}
        onChange={vi.fn()}
      />,
    );
    await type("pdf");
    fake.reply({ "/documents": { items: [], total: 0 } });
    fireEvent.click(
      await screen.findByRole("button", { name: /try again|retry/i }),
    );
    await waitFor(() =>
      expect(
        screen.getByText("No document with this name"),
      ).toBeInTheDocument(),
    );
  });
});
