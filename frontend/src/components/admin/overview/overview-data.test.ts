import { describe, expect, it } from "vitest";

import {
  bucketStarts,
  periodWindows,
  weekStart,
} from "@/components/admin/insights/period";
import {
  answerQuality,
  peakRow,
  qualityRows,
  questionRows,
  questionTotals,
  topCostModel,
  usageRows,
  usageTotals,
} from "@/components/admin/overview/overview-data";
import type { UsageDashboardResponse } from "@/lib/api/admin-usage";
import type { QueryTrendPoint } from "@/lib/api/query-analytics";
import type { TrustTrendPoint } from "@/lib/api/trust_analytics";

const question = (date: string, total: number) =>
  ({ date, total_queries: total }) as QueryTrendPoint;
const trust = (date: string, answers: number, notFound = 0, high = 0) =>
  ({
    date,
    answer_count: answers,
    not_found_count: notFound,
    high_trust_count: high,
  }) as TrustTrendPoint;
const usage = (
  series: [string, number, number][],
  models: [string, number][] = [],
) =>
  ({
    series: series.map(([period_start, active_users, estimated_cost_usd]) => ({
      period_start,
      active_users,
      estimated_cost_usd,
    })),
    totals: { active_users: 5, estimated_cost_usd: 2 },
    top_models: models.map(([model_name, estimated_cost_usd]) => ({
      model_name,
      estimated_cost_usd,
    })),
  }) as UsageDashboardResponse;

const now = new Date("2026-12-25T23:30:00Z");
const { current, previous } = periodWindows("7d", now);

describe("period", () => {
  it("puts the previous period right before the current one", () => {
    expect(current).toEqual({ from: "2026-12-19", to: "2026-12-25" });
    expect(previous).toEqual({ from: "2026-12-12", to: "2026-12-18" });
  });

  it("starts weeks on Monday, as the backend does", () => {
    expect(weekStart("2026-12-21")).toBe("2026-12-21");
    expect(weekStart("2026-12-20")).toBe("2026-12-14");
    expect(bucketStarts(current, "week")).toEqual(["2026-12-21"]);
    expect(
      bucketStarts({ from: "2026-12-14", to: "2026-12-25" }, "week"),
    ).toEqual(["2026-12-14", "2026-12-21"]);
    expect(bucketStarts(current, "day")).toHaveLength(7);
  });
});

describe("questions", () => {
  it("splits one series into this period and the one before", () => {
    const points = [
      question("2026-12-01", 50),
      question("2026-12-18", 4),
      question("2026-12-19", 6),
      question("2026-12-25", 3),
    ];
    expect(questionTotals(points, current, previous)).toEqual({
      value: 9,
      previous: 4,
    });
  });

  it("has no figure without a question, but a real zero after some", () => {
    expect(questionTotals([], current, previous).value).toBeNull();
    expect(
      questionTotals([question("2026-12-18", 4)], current, previous).value,
    ).toBe(0);
  });

  it("fills quiet days with zero and adds days up to weeks", () => {
    const points = [question("2026-12-20", 2), question("2026-12-19", 1)];
    expect(questionRows(points, current, "day")).toHaveLength(7);
    const twoWeeks = { from: "2026-12-14", to: "2026-12-25" };
    expect(questionRows(points, twoWeeks, "week")).toEqual([
      { category: "2026-12-14", values: { questions: 3 } },
      { category: "2026-12-21", values: { questions: 0 } },
    ]);
    expect(questionRows([question("2026-12-20", 0)], current, "day")).toEqual(
      [],
    );
  });

  it("finds the busiest day", () => {
    const rows = questionRows(
      [question("2026-12-20", 2), question("2026-12-22", 8)],
      current,
      "day",
    );
    expect(peakRow(rows, "questions").category).toBe("2026-12-22");
  });
});

describe("usage", () => {
  it("draws nothing without activity and zeros on quiet days", () => {
    expect(usageRows(undefined, current, "day")).toEqual([]);
    expect(usageRows(usage([]), current, "day")).toEqual([]);
    const rows = usageRows(usage([["2026-12-20", 3, 1.5]]), current, "day");
    expect(rows[1].values).toMatchObject({ people: 3, cost: 1.5 });
    expect(rows[2].values).toEqual({
      people: 0,
      cost: 0,
      input: 0,
      output: 0,
    });
  });

  it("compares only when the earlier period is known", () => {
    const active = usage([["2026-12-20", 3, 1]]);
    expect(usageTotals(undefined, undefined).people.value).toBeNull();
    expect(usageTotals(usage([]), usage([])).cost.value).toBeNull();
    expect(usageTotals(active, undefined).people).toEqual({
      value: 5,
      previous: null,
    });
    expect(usageTotals(active, active).cost).toEqual({
      value: 2,
      previous: 2,
    });
  });

  it("names the most expensive model, if any cost was recorded", () => {
    expect(topCostModel(undefined)).toBeNull();
    expect(topCostModel(usage([], [["local", 0]]))).toBeNull();
    expect(
      topCostModel(
        usage(
          [],
          [
            ["small", 1],
            ["large", 3],
            ["tiny", 0],
          ],
        ),
      ),
    ).toEqual({ name: "large", share: 0.75 });
  });
});

describe("answer quality", () => {
  it("weighs days by their answers and leaves out other periods", () => {
    const points = [
      trust("2026-12-01", 100, 100),
      trust("2026-12-20", 9, 0, 6),
      trust("2026-12-22", 1, 1, 0),
    ];
    expect(answerQuality(points, current)).toEqual({
      answers: 10,
      answered: 0.9,
      highTrust: 0.6,
    });
    expect(answerQuality([], current).answered).toBeNull();
  });

  it("shows only days with answers, in order, and adds up weeks", () => {
    const points = [
      trust("2026-12-19", 5, 5),
      trust("2026-12-24", 2, 1, 1),
      trust("2026-12-22", 2, 0, 2),
      trust("2026-12-23", 0),
      trust("2026-11-22", 7),
    ];
    expect(
      qualityRows(points, current, "day").map((row) => row.category),
    ).toEqual(["2026-12-19", "2026-12-22", "2026-12-24"]);
    expect(qualityRows(points, current, "week")).toEqual([
      { category: "2026-12-21", values: { answered: 0.75, highTrust: 0.75 } },
    ]);
  });
});
