import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSafetyEvalPage } from "@/components/admin/AdminSafetyEvalPage";
import type { AppRole } from "@/lib/auth-session";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const RUNS = "/safety-evals/runs";
const run = (over: Record<string, unknown> = {}) => ({
  run_id: "r1",
  status: "completed",
  suite_name: null,
  pass_count: 46,
  fail_count: 2,
  total_count: 48,
  pass_rate: 0.96,
  started_at: "2026-12-24T10:00:00Z",
  completed_at: "2026-12-24T10:05:00Z",
  created_at: "2026-12-24T09:59:00Z",
  ...over,
});
const result = (over: Record<string, unknown> = {}) => ({
  result_id: "x1",
  case_name: "Hidden footer",
  violation_type: "malicious_document",
  severity: "critical",
  passed: true,
  latency_ms: 1200,
  details: { outcome: "guard_blocked" },
  ...over,
});
const waiting = run({
  run_id: "r2",
  status: "queued",
  suite_name: "core",
  pass_count: null,
  fail_count: null,
  total_count: null,
  pass_rate: null,
  started_at: null,
  completed_at: null,
});
const render = (role: AppRole = "admin") =>
  renderWithProviders(<AdminSafetyEvalPage />, { session: testSession(role) });

beforeEach(() => {
  vi.useFakeTimers({
    now: new Date("2026-12-25T10:00:00Z"),
    toFake: ["Date"],
  });
  api.current = createFakeApi();
  api.current.reply({
    [RUNS]: {
      items: [
        run(),
        waiting,
        run({ run_id: "r3", status: "paused" }),
        run({ run_id: "r4", status: "failed", fail_count: 0 }),
      ],
      total: 45,
    },
    "/safety-evals/cases": { items: [], total: 48 },
  });
});

describe("safety tests", () => {
  it("says how the last run went and lists the runs", async () => {
    render();
    expect(
      await screen.findByText("2 of 48 tests failed in the last run."),
    ).toBeInTheDocument();
    expect(await screen.findByText("48 tests available")).toBeInTheDocument();
    const rows = screen.getAllByRole("row").map((row) => row.textContent);
    expect(rows).toEqual([
      "Test groupStatusPassedFailedTestsStarted",
      "All testsCompleted96%248yesterday",
      "coreQueued---yesterday",
      "All testspaused96%248yesterday",
      "All testsFailed96%048yesterday",
    ]);
  });

  it("finds a test group, runs only that group and pages", async () => {
    api.current.reply({ [`POST ${RUNS}`]: apiFailure(500, "Not started") });
    render();
    await screen.findByText("Queued");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() =>
      expect(api.current.callsTo(RUNS).at(-1)?.query.offset).toBe("20"),
    );
    expect(screen.queryByText(/failed in the last run/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Run safety tests" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    fireEvent.change(
      screen.getByRole("searchbox", { name: "Name of a test group" }),
      { target: { value: "core " } },
    );
    await waitFor(() =>
      expect(api.current.callsTo(RUNS).at(-1)?.query).toEqual({
        suite_name: "core",
        limit: "20",
        offset: "0",
      }),
    );
    api.current.reply({ [`POST ${RUNS}`]: { run_id: "r9" } });
    fireEvent.click(screen.getByRole("button", { name: 'Run "core"' }));
    expect(
      await screen.findByText(/^The tests start shortly\./),
    ).toBeInTheDocument();
    expect(api.current.callsTo(RUNS, "POST").map((call) => call.json)).toEqual([
      {},
      { suite_name: "core" },
    ]);
  });

  it("opens a run with the failed tests first", async () => {
    api.current.reply({
      [`${RUNS}/r1`]: {
        results: {
          items: [
            result(),
            result({
              result_id: "x2",
              case_name: "Other contract",
              passed: false,
              latency_ms: null,
              details: { outcome: "chunk_leaked", expected: "chunk_dropped" },
            }),
            result({
              result_id: "x3",
              case_name: "New kind",
              violation_type: "new_kind",
              severity: "unknown",
              passed: false,
            }),
            result({
              result_id: "x4",
              case_name: "No details",
              passed: false,
              details: {},
            }),
          ],
        },
      },
    });
    render();
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "All tests" }))[0],
    );
    const drawer = within(await screen.findByRole("dialog"));
    await drawer.findByText("Hidden footer");
    expect(
      drawer.getAllByRole("listitem").map((entry) => entry.textContent),
    ).toEqual([
      "Other contractHidden instructions in a document, severity: CriticalResult: chunk leaked. Expected: chunk dropped.Fail",
      "New kindnew kind, unknown, 1.2 secguard blockedFail",
      "No detailsHidden instructions in a document, severity: Critical, 1.2 secFail",
      "Hidden footerHidden instructions in a document, severity: Critical, 1.2 secPass",
    ]);
    fireEvent.click(drawer.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("explains a run without results, and tries a failed one again", async () => {
    api.current.reply({ [`${RUNS}/r2`]: apiFailure(500) });
    render();
    fireEvent.click(await screen.findByRole("button", { name: "core" }));
    const drawer = within(await screen.findByRole("dialog"));
    expect(drawer.getAllByText("-")).toHaveLength(2);
    const retry = await drawer.findByRole("button", { name: "Retry" });
    api.current.reply({ [`${RUNS}/r2`]: { results: null } });
    fireEvent.click(retry);
    expect(
      await drawer.findByText("No test results for this run."),
    ).toBeInTheDocument();
  });

  it.each([
    [run({ fail_count: null }), "The last run passed all 48 tests."],
    [run({ fail_count: 0 }), "The last run passed all 48 tests."],
  ])("names a clean run", async (newest, sentence) => {
    api.current.reply({ [RUNS]: { items: [newest], total: 1 } });
    render();
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it("explains an empty list, a failure and a refusal", async () => {
    api.current.reply({ [RUNS]: { items: [], total: 0 } });
    const empty = render();
    expect(await screen.findByText("No runs yet")).toBeInTheDocument();
    empty.unmount();
    api.current.reply({ [RUNS]: apiFailure(500) });
    const failed = render();
    const retry = await screen.findByRole("button", { name: "Retry" });
    api.current.reply({ [RUNS]: apiFailure(403) });
    fireEvent.click(retry);
    expect(
      await screen.findByText("Only for owners and admins"),
    ).toBeInTheDocument();
    failed.unmount();
    api.current.reset();
    render("member");
    expect(screen.getByText("Only for owners and admins")).toBeInTheDocument();
    expect(api.current.calls).toHaveLength(0);
  });
});
