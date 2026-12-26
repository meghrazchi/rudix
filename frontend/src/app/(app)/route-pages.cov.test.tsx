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
vi.mock("@/components/workspace/AgentTraceReplayPage", () => ({
  AgentTraceReplayPage: stub("agent-trace"),
}));
vi.mock("@/components/user/UserProfilePage", () => ({
  UserProfilePage: stub("user-profile"),
}));

import EvaluationsRoute from "./evaluations/page";
import EvaluationRunRoute from "./evaluations/runs/[runId]/page";
import UserProfileRoute from "./user/profile/page";
import AgentTraceRoute from "./workspace/agent/[runId]/trace/page";

describe("(app) route pages", () => {
  it.each([["evaluations", EvaluationsRoute]])(
    "renders the %s page component",
    (testId, Route) => {
      render(<Route />);
      expect(screen.getByTestId(testId)).toBeInTheDocument();
    },
  );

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
    expect(screen.getByTestId("evaluations").dataset.props).toBe(
      JSON.stringify({ initialRunId: "run-42" }),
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
