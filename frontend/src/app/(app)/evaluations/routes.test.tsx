import { render, screen } from "@testing-library/react";
import { redirect } from "next/navigation";
import { beforeEach, describe, expect, it, vi } from "vitest";

function stub(name: string) {
  return function Stub(props: Record<string, unknown>) {
    return <div data-testid={name}>{JSON.stringify(props)}</div>;
  };
}

vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/components/evaluations/sets/SetsPage", () => ({
  SetsPage: stub("sets"),
}));
vi.mock("@/components/evaluations/set-detail/SetPage", () => ({
  SetPage: stub("set"),
}));
vi.mock("@/components/evaluations/runs/RunsPage", () => ({
  RunsPage: stub("runs"),
}));
vi.mock("@/components/evaluations/run/RunPage", () => ({
  RunPage: stub("run"),
}));
vi.mock("@/components/evaluations/compare/ComparePage", () => ({
  ComparePage: stub("compare"),
}));
vi.mock("@/components/evaluations/calibration/CalibrationPage", () => ({
  CalibrationPage: stub("calibration"),
}));
vi.mock("@/components/evaluations/schedules/SchedulesPage", () => ({
  SchedulesPage: stub("schedules"),
}));
vi.mock("@/components/evaluations/ab-tests/AbTestsPage", () => ({
  AbTestsPage: stub("ab-tests"),
}));
vi.mock("@/components/evaluations/ab-tests/AbTestPage", () => ({
  AbTestPage: stub("ab-test"),
}));

import AbTestRoute from "./ab-tests/[testId]/page";
import AbTestsRoute from "./ab-tests/page";
import CalibrationRoute from "./calibration/page";
import SetsRoute from "./page";
import CompareRoute from "./runs/[runId]/compare/page";
import RunRoute from "./runs/[runId]/page";
import RunsRoute from "./runs/page";
import SchedulesRoute from "./schedules/page";
import SetRoute from "./sets/[setId]/page";

describe("evaluation routes", () => {
  beforeEach(() => vi.mocked(redirect).mockClear());

  it.each([
    ["ab-tests", AbTestsRoute],
    ["calibration", CalibrationRoute],
    ["runs", RunsRoute],
    ["schedules", SchedulesRoute],
  ])("opens %s", (name, Route) => {
    render(<Route />);
    expect(screen.getByTestId(name)).toBeInTheDocument();
  });

  it.each([
    ["run", () => RunRoute({ params: Promise.resolve({ runId: "x-1" }) })],
    [
      "compare",
      () => CompareRoute({ params: Promise.resolve({ runId: "x-1" }) }),
    ],
    ["set", () => SetRoute({ params: Promise.resolve({ setId: "x-1" }) })],
    [
      "ab-test",
      () => AbTestRoute({ params: Promise.resolve({ testId: "x-1" }) }),
    ],
  ])("passes the id of the address to the %s page", async (name, page) => {
    render(await page());
    expect(screen.getByTestId(name)).toHaveTextContent("x-1");
  });

  it("opens the question sets, and sends a saved run link to its page", async () => {
    render(await SetsRoute({ searchParams: Promise.resolve({}) }));
    expect(screen.getByTestId("sets")).toBeInTheDocument();
    expect(redirect).not.toHaveBeenCalled();
    await SetsRoute({ searchParams: Promise.resolve({ runId: "a/b" }) });
    expect(redirect).toHaveBeenCalledWith("/evaluations/runs/a%2Fb");
  });
});
