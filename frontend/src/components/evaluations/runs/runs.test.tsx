import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunsPage } from "@/components/evaluations/runs/RunsPage";
import { RunsTable } from "@/components/evaluations/runs/RunsTable";
import type { AppRole } from "@/lib/auth-session";
import { page, questionSet, runRow } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { currentAddress, setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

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
  setAddress("/evaluations/runs");
  fake.reply({
    "/evaluation-sets": page([questionSet()]),
    "/evaluations/runs": page([
      runRow({ totals: { cost_usd: 0.5 } as never }),
      runRow({
        evaluation_run_id: "run-2",
        evaluation_set_id: "gone",
        run_name: null,
        status: "running",
        summary: null,
        started_at: null,
        progress: { items_total: 4, items_done: 1 } as never,
      }),
      runRow({
        evaluation_run_id: "run-3",
        run_name: "Early",
        status: "queued",
        summary: null,
      }),
    ]),
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<RunsPage />, { session: testSession(role) });

describe("checks", () => {
  it("lists every check with set, result, progress and cost", async () => {
    show();
    const row = (
      await screen.findByRole("link", { name: "Friday check" })
    ).closest("tr") as HTMLElement;
    await within(row).findByText("Policies");
    expect(row).toHaveTextContent("80%");
    expect(row).toHaveTextContent("$0.50");
    // Without a name the date tells the checks apart.
    expect(screen.getByRole("link", { name: /^Check of / })).toHaveAttribute(
      "href",
      "/evaluations/runs/run-2",
    );
    expect(screen.getByText("Checking, 25% done")).toBeInTheDocument();
    expect(screen.getAllByText("Waiting").length).toBeGreaterThan(0);
    expect(
      screen.getByRole("link", { name: "Check the AI judge" }),
    ).toHaveAttribute("href", "/evaluations/calibration");
  });

  it("filters on the server and keeps the filters in the address", async () => {
    setAddress("/evaluations/runs?status=nonsense&runsPage=2");
    show();
    await screen.findByRole("option", { name: "Question set: Policies" });
    expect(fake.callsTo("/evaluations/runs")[0].query).toEqual({
      limit: "25",
      offset: "25",
    });
    fireEvent.change(screen.getByRole("combobox", { name: "State" }), {
      target: { value: "failed" },
    });
    fireEvent.change(
      await screen.findByRole("combobox", { name: "Question set" }),
      { target: { value: "set-1" } },
    );
    await waitFor(() =>
      expect(fake.callsTo("/evaluations/runs").at(-1)?.query).toEqual({
        status: "failed",
        evaluation_set_id: "set-1",
        limit: "25",
        offset: "0",
      }),
    );
    expect(currentAddress()).toBe("/evaluations/runs?status=failed&set=set-1");
  });

  it("shows the checks of one set without the set column", async () => {
    fake.reply({ "/evaluations/runs": page([runRow()], 60) });
    renderWithProviders(<RunsTable setId="set-1" />, {
      session: testSession("viewer"),
    });
    await screen.findByRole("link", { name: "Friday check" });
    expect(
      screen.queryByRole("columnheader", { name: "Question set" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() =>
      expect(fake.callsTo("/evaluations/runs").at(-1)?.query).toMatchObject({
        evaluation_set_id: "set-1",
        offset: "25",
      }),
    );
    expect(currentAddress()).toContain("runsPage=2");
  });

  it("offers a second try, and explains an empty list", async () => {
    fake.reply({ "/evaluations/runs": apiFailure(500) });
    show("viewer");
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ "/evaluations/runs": page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No checks yet")).toBeInTheDocument();
  });
});

describe("models compared", () => {
  const REPORT = "/evaluations/model-profile-report";
  const SUITES = "/evaluations/benchmark-suites";
  const profile = (name: string, patch: object = {}) => ({
    provider_profile: name,
    run_count: 3,
    latest_run_id: null,
    retrieval_hit_rate: 0.9,
    latency_ms_average: 1500,
    ...patch,
  });

  beforeEach(() => {
    setAddress("/evaluations/runs?tab=models");
    fake.reply({
      [REPORT]: {
        profiles: [
          profile("cloud_baseline", { latest_run_id: "run-1" }),
          profile("local_profile", {
            local_model_metrics: { invalid_json_rate: 0.25 },
          }),
          profile("own_profile"),
        ],
        release_gate_recommendations: [
          { provider_profile: "cloud_baseline", is_ready: true },
          {
            provider_profile: "local_profile",
            is_ready: false,
            failing_checks: ["a", "b"],
          },
        ],
      },
      [SUITES]: {
        items: [
          { suite_id: "basic", name: "Basic", description: "20 questions" },
          { suite_id: "long", name: "Long", description: "90 questions" },
        ],
      },
    });
  });

  it("puts the model setups side by side", async () => {
    show("viewer");
    expect(
      await screen.findByRole("link", { name: "Cloud model" }),
    ).toHaveAttribute("href", "/evaluations/runs/run-1");
    expect(screen.getByText("No, 2 limits missed")).toBeInTheDocument();
    expect(screen.getByText("Local model")).toBeInTheDocument();
    // A number only local models have gets its own column.
    expect(
      screen.getByRole("columnheader", { name: /Unreadable model replies/ }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Run a standard test" }),
    ).toBeNull();
  });

  it("starts a standard test and links to its check", async () => {
    fake.reply({
      [`POST ${SUITES}/long/run`]: apiFailure(500, "Busy"),
    });
    show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Run a standard test" }),
    );
    fireEvent.change(await screen.findByLabelText("Test"), {
      target: { value: "long" },
    });
    expect(screen.getByText("90 questions")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Model setup"), {
      target: { value: "local_profile" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({
      [`POST ${SUITES}/long/run`]: { evaluation_run_id: "run-8" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(
      await screen.findByRole("link", { name: "Open the check" }),
    ).toHaveAttribute("href", "/evaluations/runs/run-8");
    expect(fake.callsTo(`${SUITES}/long/run`, "POST")[0].json).toEqual({
      suite_id: "long",
      provider_profile: "local_profile",
    });
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("offers a second try for the report and for the tests", async () => {
    fake.reply({ [REPORT]: apiFailure(500), [SUITES]: apiFailure(500) });
    show();
    let retry = await screen.findByRole("button", { name: /retry|try again/i });
    fake.reply({
      [REPORT]: { profiles: [], release_gate_recommendations: [] },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No model has been compared yet"),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Run a standard test" }),
    );
    retry = await screen.findByRole("button", { name: /retry|try again/i });
    fake.reply({ [SUITES]: { items: [] } });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No standard tests available"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  });
});
