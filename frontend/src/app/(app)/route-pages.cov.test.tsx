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

vi.mock("@/components/verified-answers/AdminVerifiedAnswersPage", () => ({
  AdminVerifiedAnswersPage: stub("verified-answers"),
}));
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
vi.mock("@/components/admin/AdminAccessDebuggerPage", () => ({
  AdminAccessDebuggerPage: stub("access-debugger"),
}));
vi.mock("@/components/admin/AdminChatToolsPage", () => ({
  AdminChatToolsPage: stub("chat-tools"),
}));
vi.mock("@/components/admin/AdminFreshnessThresholdPage", () => ({
  AdminFreshnessThresholdPage: stub("freshness"),
}));
vi.mock("@/components/admin/AdminMonitoringPage", () => ({
  AdminMonitoringPage: stub("monitoring"),
}));
vi.mock("@/components/admin/AdminQueryAnalyticsPage", () => ({
  AdminQueryAnalyticsPage: stub("query-analytics"),
}));
vi.mock("@/components/admin/AdminServiceAccountsPage", () => ({
  AdminServiceAccountsPage: stub("service-accounts"),
}));
vi.mock("@/components/admin/AdminTeamPage", () => ({
  AdminTeamPage: stub("team"),
}));
vi.mock("@/components/admin/AdminWebhooksPage", () => ({
  AdminWebhooksPage: stub("webhooks"),
}));
vi.mock("@/components/user/UserProfilePage", () => ({
  UserProfilePage: stub("user-profile"),
}));

import AccessDebuggerRoute from "./admin/access-debugger/page";
import ChatToolsRoute from "./admin/chat-tools/page";
import FreshnessRoute from "./admin/freshness-thresholds/page";
import MonitoringRoute from "./admin/monitoring/page";
import QueryAnalyticsRoute from "./admin/query-analytics/page";
import ServiceAccountsRoute from "./admin/service-accounts/page";
import TeamRoute from "./admin/team/page";
import VerifiedAnswersRoute, {
  metadata as verifiedAnswersMetadata,
} from "./admin/verified-answers/page";
import WebhooksRoute from "./admin/webhooks/page";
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
    ["access-debugger", AccessDebuggerRoute],
    ["chat-tools", ChatToolsRoute],
    ["freshness", FreshnessRoute],
    ["monitoring", MonitoringRoute],
    ["query-analytics", QueryAnalyticsRoute],
    ["service-accounts", ServiceAccountsRoute],
    ["team", TeamRoute],
    ["verified-answers", VerifiedAnswersRoute],
    ["webhooks", WebhooksRoute],
    ["evaluations", EvaluationsRoute],
    ["runs", RunsRoute],
    ["calibration", CalibrationRoute],
    ["schedules", SchedulesRoute],
  ])("renders the %s page component", (testId, Route) => {
    render(<Route />);
    expect(screen.getByTestId(testId)).toBeInTheDocument();
  });

  it("exposes the verified answers page title", () => {
    expect(verifiedAnswersMetadata).toEqual({
      title: "Knowledge Cards – Admin",
    });
  });

  it("wraps the user profile in its section container", () => {
    render(<UserProfileRoute />);
    const profile = screen.getByTestId("user-profile");
    expect(profile.parentElement?.tagName).toBe("SECTION");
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
