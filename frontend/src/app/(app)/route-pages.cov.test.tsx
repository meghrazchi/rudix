import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

function stub(name: string) {
  return function Stub(props: Record<string, unknown>) {
    return (
      <div data-testid={name} data-props={JSON.stringify(props)}>
        {name}
      </div>
    );
  };
}

vi.mock("@/components/evaluations/EvaluationsPage", () => ({
  EvaluationsPage: stub("evaluations"),
}));
vi.mock("@/components/evaluations/run-center/RunsPage", () => ({
  RunsPage: stub("runs"),
}));
vi.mock("@/components/evaluations/run-center/RunPage", () => ({
  RunPage: stub("run"),
}));
vi.mock("@/components/evaluations/run-center/ComparePage", () => ({
  ComparePage: stub("compare"),
}));
vi.mock("@/components/evaluations/run-center/CalibrationPage", () => ({
  CalibrationPage: stub("calibration"),
}));
vi.mock("@/components/evaluations/run-center/SchedulesPage", () => ({
  SchedulesPage: stub("schedules"),
}));
vi.mock("@/components/workspace/AgentTraceReplayPage", () => ({
  AgentTraceReplayPage: stub("agent-trace"),
}));
vi.mock("@/components/user/UserProfilePage", () => ({
  UserProfilePage: stub("user-profile"),
}));

import CalibrationRoute from "./evaluations/calibration/page";
import EvaluationsRoute from "./evaluations/page";
import CompareRoute from "./evaluations/runs/[runId]/compare/page";
import RunsRoute from "./evaluations/runs/page";
import SchedulesRoute from "./evaluations/schedules/page";
import EvaluationRunRoute from "./evaluations/runs/[runId]/page";
import UserProfileRoute from "./user/profile/page";
import AgentTraceRoute from "./workspace/agent/[runId]/trace/page";

describe("(app) route pages", () => {
  it.each([
    ["evaluations", EvaluationsRoute],
    ["runs", RunsRoute],
    ["calibration", CalibrationRoute],
    ["schedules", SchedulesRoute],
  ])("renders the %s page component", (testId, Route) => {
    render(<Route />);
    expect(screen.getByTestId(testId)).toBeInTheDocument();
  });

  // The page brings its own container since the redesign.
  it("renders the user profile without a wrapper of its own", () => {
    const { container } = render(<UserProfileRoute />);
    expect(screen.getByTestId("user-profile").parentElement).toBe(container);
  });

  it("passes the awaited run id to the evaluation run page", async () => {
    const ui = await EvaluationRunRoute({
      params: Promise.resolve({ runId: "run-42" }),
    });
    render(ui);
    expect(screen.getByTestId("run").dataset.props).toBe(
      JSON.stringify({ runId: "run-42" }),
    );
  });

  it("passes the run and the reference to the compare page", async () => {
    const ui = await CompareRoute({
      params: Promise.resolve({ runId: "run-42" }),
      searchParams: Promise.resolve({ reference: "run-7" }),
    });
    render(ui);
    expect(screen.getByTestId("compare").dataset.props).toBe(
      JSON.stringify({ runId: "run-42", initialReference: "run-7" }),
    );
  });

  it("passes the awaited run id to the agent trace page", async () => {
    const ui = await AgentTraceRoute({
      params: Promise.resolve({ runId: "agent-7" }),
    });
    render(ui);
    expect(screen.getByTestId("agent-trace").dataset.props).toBe(
      JSON.stringify({ runId: "agent-7" }),
    );
  });
});
