import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PassMarksTab } from "@/components/evaluations/pass-marks/PassMarksTab";
import type { AppRole } from "@/lib/auth-session";
import { page, runRow } from "@/test/evaluations";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";
import { testSession } from "@/test/session";

const api = vi.hoisted(() => ({ request: vi.fn(), download: vi.fn() }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: api.request,
}));
vi.mock("@/lib/evaluations/run-format", async (original) => ({
  ...(await original<object>()),
  downloadBlob: api.download,
}));

const fake = createFakeApi();
const PATH = "/quality-gates";
const MARK = {
  quality_gate_id: "gate-1",
  name: "Release",
  thresholds: {
    overall_score_min: null,
    faithfulness_score_min: 0.8,
    latency_ms_p95_max: 2500,
    some_future_rate_min: 0.5,
  },
};
const result = (id: string, patch: object = {}) => ({
  gate_run_id: id,
  verdict: "passed",
  created_at: "2026-12-05T00:00:00Z",
  evaluation_run_id: "run-1",
  failed_checks: [],
  override_reason: null,
  ...patch,
});

beforeEach(() => {
  fake.reset();
  api.request.mockImplementation(fake.request);
  api.download.mockReset();
  fake.reply({
    [PATH]: page([MARK]),
    [`${PATH}/gate-1/runs`]: page([]),
    "/evaluations/runs": page([runRow()]),
  });
});

const show = (role: AppRole = "admin") =>
  renderWithProviders(<PassMarksTab setId="set-1" />, {
    session: testSession(role),
  });
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const open = async (role?: AppRole) => {
  show(role);
  fireEvent.click(await screen.findByText("Release"));
  return screen.findByRole("dialog");
};

describe("pass marks", () => {
  it("lists every limit in words, also one the form does not know", async () => {
    show("viewer");
    await screen.findByText("Release");
    expect(
      screen.getByText("True to the sources: at least 80%"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Time of the slowest 5%: at most 2.5 sec"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("some future rate: at least 50%"),
    ).toBeInTheDocument();
    expect(screen.getByText(/whole organization/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New pass mark" })).toBeNull();
  });

  it("creates one from the limits that were filled in", async () => {
    fake.reply({ [`POST ${PATH}`]: MARK });
    show();
    await screen.findByText("Release");
    press("New pass mark");
    await screen.findByRole("dialog");
    const save = () => screen.getByRole("button", { name: "Save" });
    fill("Name", "Nightly");
    expect(save()).toBeDisabled();
    fill("True to the sources, at least (%)", "80");
    fill("Time of the slowest 5%, at most (seconds)", "2.5");
    await waitFor(() => expect(save()).toBeEnabled());
    press("Save");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const sent = fake.callsTo(PATH, "POST")[0].json as {
      name: string;
      thresholds: Record<string, number | null>;
    };
    expect(sent.name).toBe("Nightly");
    expect(
      Object.entries(sent.thresholds).filter(([, value]) => value !== null),
    ).toEqual(
      expect.arrayContaining([
        ["faithfulness_score_min", 0.8],
        ["latency_ms_p95_max", 2500],
      ]),
    );
  });

  it("changes one and keeps the limits it does not show", async () => {
    fake.reply({ [`PATCH ${PATH}/gate-1`]: apiFailure(500, "Busy") });
    show();
    await screen.findByText("Release");
    await chooseRowAction("Edit", "Release");
    expect(
      await screen.findByLabelText("True to the sources, at least (%)"),
    ).toHaveValue(80);
    fill("True to the sources, at least (%)", "");
    press("Save");
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    expect(fake.callsTo(`${PATH}/gate-1`, "PATCH")[0].json).toMatchObject({
      thresholds: {
        faithfulness_score_min: null,
        latency_ms_p95_max: 2500,
        some_future_rate_min: 0.5,
      },
    });
    press("Cancel");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("deletes after asking", async () => {
    fake.reply({ [`DELETE ${PATH}/gate-1`]: null });
    show();
    await screen.findByText("Release");
    await chooseRowAction("Delete", "Release");
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Delete Release?");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("offers a second try, and explains an empty list", async () => {
    fake.reply({ [PATH]: apiFailure(500) });
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [PATH]: page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No pass marks yet")).toBeInTheDocument();
  });
});

describe("results of a pass mark", () => {
  const RESULTS = `${PATH}/gate-1/runs`;

  it("tests a finished check of this set", async () => {
    fake.reply({ [`POST ${PATH}/gate-1/runs`]: apiFailure(500, "Busy") });
    await open();
    expect(await screen.findByText("No results yet")).toBeInTheDocument();
    const test = screen.getByRole("button", { name: "See if it passes" });
    expect(test).toBeDisabled();
    await screen.findByRole("option", { name: "Friday check" });
    fill("Finished check of this set", "run-1");
    fireEvent.click(test);
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({
      [`POST ${PATH}/gate-1/runs`]: {},
      [RESULTS]: page([result("result-1")]),
    });
    fireEvent.click(test);
    expect(await screen.findByText("Passed")).toBeInTheDocument();
    expect(fake.callsTo(`${PATH}/gate-1/runs`, "POST")[0].json).toEqual({
      evaluation_run_id: "run-1",
      safety_eval_run_id: null,
    });
    expect(fake.callsTo("/safety-evals/runs")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("asks for a safety test only when the mark needs one", async () => {
    fake.reply({
      [PATH]: page([{ ...MARK, thresholds: { safety_pass_rate_min: 1 } }]),
      "/safety-evals/runs": {
        items: [{ run_id: "safe-1", created_at: "2026-12-05T00:00:00Z" }],
      },
      [`POST ${PATH}/gate-1/runs`]: {},
    });
    await open();
    await screen.findByRole("option", { name: /^Check of/ });
    fill("Safety test", "safe-1");
    press("See if it passes");
    await waitFor(() =>
      expect(fake.callsTo(`${PATH}/gate-1/runs`, "POST")[0]?.json).toEqual({
        evaluation_run_id: null,
        safety_eval_run_id: "safe-1",
      }),
    );
  });

  it("says when the checks or safety tests do not load", async () => {
    fake.reply({
      [PATH]: page([{ ...MARK, thresholds: { safety_pass_rate_min: 1 } }]),
      "/safety-evals/runs": apiFailure(500, "No safety tests"),
    });
    await open();
    expect(await screen.findByText("No safety tests")).toBeInTheDocument();
    fake.reply({ "/evaluations/runs": apiFailure(500, "No checks") });
    cleanup();
    await open();
    expect(await screen.findByText("No checks")).toBeInTheDocument();
  });

  it("says what was missed, and lets a person accept it with a reason", async () => {
    fake.reply({
      [RESULTS]: page([
        result("result-1", {
          verdict: "failed",
          failed_checks: [
            { metric: "faithfulness_score", actual: 0.7, threshold: 0.8 },
          ],
        }),
        result("result-2", {
          verdict: "overridden",
          evaluation_run_id: null,
          override_reason: "Known problem",
        }),
      ]),
      [`POST ${PATH}/runs/result-1/override`]: apiFailure(500, "Busy"),
    });
    await open();
    expect(
      await screen.findByText("True to the sources: 70%, the limit is 80%"),
    ).toBeInTheDocument();
    expect(screen.getByText("Known problem")).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Open the check" }),
    ).toHaveLength(1);
    press("Accept anyway");
    press("Cancel");
    press("Accept anyway");
    const accept = screen.getByRole("button", { name: "Accept anyway" });
    fill("Why is it accepted?", "too short");
    expect(accept).toBeDisabled();
    fill("Why is it accepted?", "  Known and accepted ");
    fireEvent.click(accept);
    expect(await screen.findByText("Busy")).toBeInTheDocument();
    fake.reply({ [`POST ${PATH}/runs/result-1/override`]: {} });
    fireEvent.click(accept);
    await waitFor(() =>
      expect(screen.queryByLabelText("Why is it accepted?")).toBeNull(),
    );
    expect(
      fake.callsTo(`${PATH}/runs/result-1/override`, "POST")[0].json,
    ).toEqual({ reason: "Known and accepted" });
  });

  it("only shows and downloads for people who read", async () => {
    fake.reply({
      [RESULTS]: page([result("result-1", { verdict: "failed" })]),
      [`${PATH}/runs/result-1/report/download`]: new Blob(["x"]),
    });
    await open("viewer");
    fireEvent.click(
      await screen.findByRole("button", { name: "Download report" }),
    );
    await waitFor(() => expect(api.download).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Accept anyway" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "See if it passes" }),
    ).toBeNull();
  });

  it("offers a second try when the results do not load", async () => {
    fake.reply({ [RESULTS]: apiFailure(500) });
    await open("viewer");
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    fake.reply({ [RESULTS]: page([]) });
    fireEvent.click(retry);
    expect(await screen.findByText("No results yet")).toBeInTheDocument();
  });
});
