import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunPage } from "@/components/evaluations/run/RunPage";
import type { AppRole } from "@/lib/auth-session";
import { page, questionSet, runDetail, runRow } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({
  request: vi.fn(),
  download: vi.fn(),
  poll: [] as ((query: object) => number | false)[],
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("@/lib/evaluations/run-format", async (original) => ({
  ...(await original<object>()),
  downloadBlob: api.download,
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: (decide: (query: object) => number | false) => {
    api.poll.push(decide);
    return false;
  },
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/components/evaluations/run/RunQuestions", () => ({
  RunQuestions: () => <p>the questions</p>,
}));

const fake = createFakeApi();
const RUN = "/evaluations/runs/run-1";
const REFERENCE = "/evaluation-sets/set-1/reference-run";

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  api.download.mockReset();
  api.poll.length = 0;
  setAddress(RUN);
  fake.reply({
    [RUN]: runDetail(),
    "/evaluation-sets": page([questionSet()]),
    "/evaluations/runs": page([
      runRow(),
      runRow({
        evaluation_run_id: "r0",
        created_at: "2026-12-04T00:00:00Z",
        summary: null,
      }),
      runRow({
        evaluation_run_id: "r00",
        created_at: "2026-12-03T00:00:00Z",
        summary: { overall_score: 0.75 },
      }),
    ]),
    [REFERENCE]: { reference_run_id: null },
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<RunPage runId="run-1" />, {
    session: testSession(role),
  });
const opened = () =>
  screen.findByRole("heading", { level: 1, name: "Friday check" });

describe("check", () => {
  it("shows the result and the change since the check before", async () => {
    show();
    await opened();
    expect(await screen.findByText("5 points better")).toBeInTheDocument();
    expect(screen.getByText("80%")).toBeInTheDocument();
    expect(screen.getByText("9 of 10")).toBeInTheDocument();
    expect(
      await screen.findByRole("link", { name: "Policies" }),
    ).toHaveAttribute("href", "/evaluations/sets/set-1");
    expect(screen.getByText("the questions")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    expect(await screen.findByText("Details for support")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Numbers" }));
    expect(await screen.findByText("Result", { selector: "dt" })).toBeVisible();
  });

  it("invents nothing for a check without a result", async () => {
    fake.reply({
      [RUN]: runDetail({
        status: "failed",
        summary: null,
        started_at: null,
        config: {},
        failure_reason: "No model",
        engine: "v1",
      }),
      "/evaluation-sets": page([]),
    });
    show("viewer");
    expect(
      await screen.findByRole("heading", { level: 1, name: /^Check of/ }),
    ).toBeInTheDocument();
    expect(screen.getByText(/The check failed\. No model/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open question set" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("-").length).toBeGreaterThanOrEqual(3);
    // People who only read may compare and export, not start anything.
    expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();
    expect(screen.getByRole("link", { name: "Compare" })).toBeInTheDocument();
  });

  it("offers a second try when it does not load", async () => {
    fake.reply({ [RUN]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [RUN]: runDetail() });
    fireEvent.click(retry);
    await opened();
  });

  it("asks again only while the check works, never after an error", async () => {
    show();
    await opened();
    const [decide] = api.poll;
    const state = (status: string, run?: string) =>
      decide({ state: { status, data: run ? { status: run } : undefined } });
    expect(state("success", "running")).toBe(4000);
    expect(state("success", "completed")).toBe(false);
    expect(state("pending")).toBe(false);
    expect(state("error", "running")).toBe(false);
  });
});

describe("notices of a check", () => {
  it("shows how far each setup is", async () => {
    fake.reply({
      [RUN]: runDetail({
        status: "running",
        config: {
          run_name: "Friday check",
          comparison_targets: [{ label: "Small" }, {}],
        },
        progress: {
          items_total: 4,
          items_done: 1,
          targets: [
            { target_index: 0, items_done: 1, items_total: 2 },
            { target_index: 1, items_done: 0, items_total: 2 },
          ],
        } as never,
      }),
    });
    show();
    expect(
      await screen.findByLabelText("All questions: 1 of 4 (25%)"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Small: 1 of 2 (50%)")).toBeInTheDocument();
    expect(screen.getByLabelText("Setup 2: 0 of 2 (0%)")).toBeInTheDocument();
  });

  it("shows one bar for one setup, and waits without numbers", async () => {
    fake.reply({
      [RUN]: runDetail({
        status: "running",
        progress: { items_total: 4, items_done: 1 } as never,
      }),
    });
    const view = show();
    await screen.findByLabelText("All questions: 1 of 4 (25%)");
    expect(screen.getAllByRole("progressbar")).toHaveLength(1);
    view.unmount();
    fake.reply({ [RUN]: runDetail({ status: "queued" }) });
    show();
    expect(
      await screen.findByText("The check is waiting to start."),
    ).toBeInTheDocument();
  });

  it("says why the result is not complete", async () => {
    fake.reply({
      [RUN]: runDetail({
        outcome: "budget_exceeded",
        totals: { cost_usd: 2, cost_limit_enforced: false } as never,
        progress: { items_errored: 1 } as never,
      }),
    });
    show();
    expect(
      await screen.findByText(/cost limit was reached after \$2\.00/),
    ).toBeInTheDocument();
    expect(screen.getByText(/could not be applied/)).toBeInTheDocument();
    expect(
      screen.getByText(/1 answer could not be produced/),
    ).toBeInTheDocument();
  });

  it("names the code when a failed check has no reason", async () => {
    fake.reply({
      [RUN]: runDetail({ status: "failed", error_code: "worker_lost" }),
    });
    show();
    expect(await screen.findByText(/worker_lost/)).toBeInTheDocument();
  });
});

describe("actions of a check", () => {
  it("checks again and opens the new check", async () => {
    fake.reply({ [`POST ${RUN}/rerun`]: apiFailure(500, "Busy") });
    show();
    await opened();
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({ [`POST ${RUN}/rerun`]: { evaluation_run_id: "run-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() =>
      expect(currentAddress()).toBe("/evaluations/runs/run-2"),
    );
    expect(screen.queryByText("Busy")).toBeNull();
  });

  it("stops a working check of the newer engine", async () => {
    fake.reply({
      [RUN]: runDetail({ status: "running" }),
      [`POST ${RUN}/cancel`]: { evaluation_run_id: "run-1" },
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await waitFor(() =>
      expect(fake.callsTo(`${RUN}/cancel`, "POST")).toHaveLength(1),
    );
    expect(currentAddress()).toBe(RUN);
    expect(screen.queryByRole("link", { name: "Compare" })).toBeNull();
  });

  it.each([
    ["is already stopping", { status: "cancelling" }],
    ["belongs to the earlier engine", { status: "running", engine: "v1" }],
  ])("cannot stop one that %s", async (_name, patch) => {
    fake.reply({ [RUN]: runDetail(patch as never) });
    show();
    await opened();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("asks the failed questions again when there are some", async () => {
    fake.reply({
      [RUN]: runDetail({ progress: { items_retryable: 2 } as never }),
      [`POST ${RUN}/retry`]: { evaluation_run_id: "run-1" },
    });
    show();
    await opened();
    await chooseRowAction("Ask failed questions again", "Check");
    await waitFor(() =>
      expect(fake.callsTo(`${RUN}/retry`, "POST")).toHaveLength(1),
    );
  });

  it("makes the check the reference of its set, and undoes it", async () => {
    fake.reply({ [`PUT ${REFERENCE}`]: {} });
    show();
    await opened();
    await waitFor(() => expect(fake.callsTo(REFERENCE)).toHaveLength(1));
    fake.reply({ [REFERENCE]: { reference_run_id: "run-1" } });
    await chooseRowAction("Use as reference", "Check");
    await waitFor(() => expect(fake.callsTo(REFERENCE)).toHaveLength(2));
    await chooseRowAction("Stop using as reference", "Check");
    await waitFor(() =>
      expect(fake.callsTo(REFERENCE, "PUT").map((call) => call.json)).toEqual([
        { run_id: "run-1" },
        { run_id: null },
      ]),
    );
  });

  it("exports in both formats and leads to the steps", async () => {
    fake.reply({ [`${RUN}/export`]: new Blob(["x"]) });
    show("viewer");
    await opened();
    await chooseRowAction("Export as CSV", "Check");
    await waitFor(() => expect(api.download).toHaveBeenCalled());
    expect(api.download.mock.calls[0][1]).toBe("evaluation-run-run-1.csv");
    await chooseRowAction("Export as JSON", "Check");
    await waitFor(() => expect(api.download).toHaveBeenCalledTimes(2));
    await openRowMenu("Check");
    fireEvent.click(screen.getByRole("button", { name: "Follow the steps" }));
    expect(currentAddress()).toMatch(/^\/rag-pipeline\?.*run-1/);
  });
});
