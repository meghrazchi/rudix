import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";

import { CalibrationPage } from "./CalibrationPage";
import { ComparePage } from "./ComparePage";
import { SchedulesPage } from "./SchedulesPage";
import {
  apiError,
  OTHER_ID,
  RUN_ID,
  runDetail,
  session,
  SET_ID,
} from "./test-support";

const api = vi.hoisted(() => ({
  getRun: vi.fn(),
  listRuns: vi.fn(),
  getReferenceRun: vi.fn(),
  setReferenceRun: vi.fn(),
  getComparison: vi.fn(),
  listChangedItems: vi.fn(),
  getCalibration: vi.fn(),
  listCalibrationExamples: vi.fn(),
  addCalibrationExample: vi.fn(),
  deleteCalibrationExample: vi.fn(),
  startCalibration: vi.fn(),
  listSchedules: vi.fn(),
  createSchedule: vi.fn(),
  updateSchedule: vi.fn(),
  deleteSchedule: vi.fn(),
}));
const datasets = vi.hoisted(() => ({ listEvaluationSets: vi.fn() }));
const auth = vi.hoisted(() => ({ useAuthSession: vi.fn() }));

vi.mock("@/lib/api/evaluation-runs", () => api);
vi.mock("@/lib/api/evaluations", () => datasets);
vi.mock("@/lib/use-auth-session", () => auth);

const candidate = (id: string, name: string | null) => ({
  evaluation_run_id: id,
  run_name: name,
});
const metric = (patch: Record<string, unknown>) => ({
  n: 12,
  reference: 0.5,
  candidate: 0.7,
  difference: 0.2,
  ci: { low: 0.1, high: 0.3 },
  p_value: 0.01,
  ...patch,
});
const comparison = {
  reference_run_id: OTHER_ID,
  candidate_run_id: RUN_ID,
  comparable: true,
  fingerprint_differences: [
    { field: "model", reference: "a", candidate: "b" },
    { field: "top_k", reference: null, candidate: null },
  ],
  items: {},
  metrics: {
    a: metric({ regression: true }),
    b: metric({ improvement: true }),
    c: metric({ not_comparable_reason: "judge", ci: null }),
    d: metric({ insufficient_data: true }),
    e: metric({}),
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  auth.useAuthSession.mockReturnValue(session("owner"));
  api.getRun.mockResolvedValue(runDetail());
  api.listRuns.mockResolvedValue({
    items: [
      candidate(RUN_ID, "self"),
      candidate(OTHER_ID, "baseline"),
      candidate("bbbbbbbb-0000", null),
    ],
  });
  api.getReferenceRun.mockResolvedValue({ reference_run_id: OTHER_ID });
  api.setReferenceRun.mockResolvedValue({});
  api.getComparison.mockResolvedValue(comparison);
  api.listChangedItems.mockResolvedValue({
    items: [
      {
        question_id: "q1",
        question: "First?",
        change: "regressed",
        reference_answer: "yes",
        candidate_answer: null,
      },
      {
        question_id: "q2",
        question: "Second?",
        change: "fixed",
        reference_answer_restricted: true,
        candidate_answer: "ok",
      },
    ],
    next_after_question_id: "q2",
  });
  datasets.listEvaluationSets.mockResolvedValue({
    items: [{ evaluation_set_id: SET_ID, name: "Policies" }],
  });
});

describe("ComparePage", () => {
  it("compares against the pinned run and lists changes", async () => {
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    expect(await screen.findByText("Regression")).toBeInTheDocument();
    for (const label of [
      "Improvement",
      "Different judge",
      "Too few questions to decide",
      "No clear change",
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(await screen.findByText("First?")).toBeInTheDocument();
    expect(screen.getByText("No answer")).toBeInTheDocument();
    expect(screen.getByText(/Hidden/)).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "baseline (pinned)" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.listChangedItems).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({ after_question_id: "q2" }),
      ),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Previous" }));
    fireEvent.change(screen.getByLabelText("Kind of change"), {
      target: { value: "fixed" },
    });
    await waitFor(() =>
      expect(api.listChangedItems).toHaveBeenLastCalledWith(
        RUN_ID,
        expect.objectContaining({ change: "fixed" }),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: "Unpin" }));
    await waitFor(() =>
      expect(api.setReferenceRun).toHaveBeenCalledWith(SET_ID, null),
    );
    fireEvent.change(screen.getByLabelText("Reference"), {
      target: { value: "bbbbbbbb-0000" },
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Pin as reference" }),
    );
    await waitFor(() =>
      expect(api.setReferenceRun).toHaveBeenLastCalledWith(
        SET_ID,
        "bbbbbbbb-0000",
      ),
    );
  });

  it("asks for a reference and hides pinning from viewers", async () => {
    auth.useAuthSession.mockReturnValue(session("viewer"));
    api.getReferenceRun.mockResolvedValue({ reference_run_id: null });
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    expect(
      await screen.findByText("Choose a reference run to compare with"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("starts from the requested reference and shows a failure", async () => {
    api.getComparison.mockRejectedValue(apiError(409));
    renderWithProviders(
      <ComparePage runId={RUN_ID} initialReference={OTHER_ID} />,
    );
    expect(
      await screen.findByRole("button", { name: /retry/i }),
    ).toBeInTheDocument();
  });

  it("shows a comparison without differences or changes", async () => {
    api.getComparison.mockResolvedValue({
      ...comparison,
      comparable: true,
      fingerprint_differences: [],
    });
    api.listChangedItems.mockResolvedValue({ items: [] });
    renderWithProviders(<ComparePage runId={RUN_ID} />);
    expect(await screen.findByText("No question changed")).toBeInTheDocument();
    expect(screen.queryByText("What differs between the runs")).toBeNull();
  });
});

describe("CalibrationPage", () => {
  beforeEach(() => {
    api.getCalibration.mockResolvedValue({
      judge: { provider: "openai", model: "m", prompt_version: "1" },
      verified: false,
      stale: true,
      example_count: 1,
      judge_errors: 2,
      metrics: { faithfulness: { n: 1, agreement_rate: 1 }, relevance: {} },
    });
    api.listCalibrationExamples.mockResolvedValue({
      items: [
        {
          example_id: "e1",
          question: "Cal?",
          answer: "A",
          human_scores: { faithfulness: 1 },
        },
      ],
      next_after_id: "e1",
    });
    api.startCalibration.mockResolvedValue({ calibration_id: "c" });
    api.deleteCalibrationExample.mockResolvedValue(undefined);
    api.addCalibrationExample.mockResolvedValue({});
  });

  it("runs, pages, adds and deletes", async () => {
    renderWithProviders(<CalibrationPage />);
    expect(await screen.findByText("Cal?")).toBeInTheDocument();
    expect(screen.getByText(/Not verified - labels/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run calibration" }));
    expect(await screen.findByText("Calibration started")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.listCalibrationExamples).toHaveBeenLastCalledWith("e1"),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Previous" }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(api.deleteCalibrationExample).not.toHaveBeenCalled();
    const ask = screen.getByRole("alertdialog");
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Delete",
      }),
    );
    await waitFor(() =>
      expect(api.deleteCalibrationExample.mock.calls[0][0]).toBe("e1"),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());

    const form = screen.getByRole("form", { name: "Add an example" });
    fireEvent.submit(form);
    expect(
      await screen.findByText("Give at least one score"),
    ).toBeInTheDocument();
    const fill = (label: RegExp, value: string) =>
      fireEvent.change(within(form).getByLabelText(label), {
        target: { value },
      });
    fill(/^Question/, "q");
    fill(/^Answer/, "a");
    fill(/^Passages/, "one\n\n two \n\n");
    fill(/^faithfulness/, "1");
    fireEvent.submit(form);
    await waitFor(() =>
      expect(api.addCalibrationExample).toHaveBeenCalledWith({
        question: "q",
        answer: "a",
        expected_answer: null,
        context: ["one", "two"],
        human_scores: { faithfulness: 1 },
      }),
    );
  });

  it("is read only for viewers and shows empty examples", async () => {
    auth.useAuthSession.mockReturnValue(session("viewer"));
    api.getCalibration.mockResolvedValue({
      judge: { provider: "p", model: "m", prompt_version: "1" },
      verified: true,
      stale: false,
      example_count: 0,
    });
    api.listCalibrationExamples.mockResolvedValue({ items: [] });
    renderWithProviders(<CalibrationPage />);
    expect(
      await screen.findByText("No labelled examples yet"),
    ).toBeInTheDocument();
    expect(await screen.findByText("Verified")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("lets viewers read examples without actions", async () => {
    auth.useAuthSession.mockReturnValue(session("viewer"));
    renderWithProviders(<CalibrationPage />);
    expect(await screen.findByText("Cal?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });
});

describe("SchedulesPage", () => {
  const schedule = {
    schedule_id: "s1",
    evaluation_set_id: SET_ID,
    name: "Nightly",
    cron: "0 2 * * *",
    timezone: "UTC",
    enabled: true,
    next_run_at: "2026-01-01T00:00:00Z",
    last_run_at: "2026-01-01T00:00:00Z",
    last_run_id: RUN_ID,
    disabled_reason: null,
    last_error_code: null,
  };

  beforeEach(() => {
    api.listSchedules.mockResolvedValue({
      items: [
        schedule,
        {
          ...schedule,
          schedule_id: "s2",
          evaluation_set_id: "cccccccc-0000",
          name: "Old",
          enabled: false,
          next_run_at: null,
          last_run_id: null,
          last_run_at: null,
          disabled_reason: "access_denied",
          last_error_code: "quota_exceeded",
        },
      ],
      next_after_id: "s2",
    });
    api.createSchedule.mockResolvedValue(schedule);
    api.updateSchedule.mockResolvedValue(schedule);
    api.deleteSchedule.mockResolvedValue(undefined);
  });

  it("creates, edits, toggles, deletes and pages", async () => {
    renderWithProviders(<SchedulesPage />);
    expect(await screen.findByText("Nightly")).toBeInTheDocument();
    expect(screen.getByText("access_denied")).toBeInTheDocument();

    const form = () => screen.getByRole("form", { name: "New schedule" });
    fireEvent.submit(form());
    await screen.findAllByText("This field is required");
    const fill = (label: RegExp, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    await screen.findByRole("option", { name: "Policies" });
    fill(/^Dataset/, SET_ID);
    fill(/^Name/, "Weekly");
    fill(/^Cron expression/, "bad");
    fireEvent.submit(form());
    expect(await screen.findByText("Use five cron fields")).toBeInTheDocument();
    fill(/^Cron expression/, "0 3 * * 1");
    fireEvent.submit(form());
    await waitFor(() =>
      expect(api.createSchedule).toHaveBeenCalledWith({
        name: "Weekly",
        cron: "0 3 * * 1",
        timezone: "UTC",
        evaluation_set_id: SET_ID,
        enabled: true,
      }),
    );

    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.submit(screen.getByRole("form", { name: "Edit schedule" }));
    await waitFor(() =>
      expect(api.updateSchedule).toHaveBeenCalledWith("s1", {
        name: "Nightly",
        cron: "0 2 * * *",
        timezone: "UTC",
      }),
    );
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "Edit" }))[0],
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("button", { name: "Disable" }));
    await waitFor(() =>
      expect(api.updateSchedule).toHaveBeenCalledWith("s1", {
        enabled: false,
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Enable" })).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Enable" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    expect(api.deleteSchedule).not.toHaveBeenCalled();
    const ask = screen.getByRole("alertdialog", {
      name: "Delete the schedule Nightly?",
    });
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Delete",
      }),
    );
    await waitFor(() => expect(api.deleteSchedule.mock.calls[0][0]).toBe("s1"));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.listSchedules).toHaveBeenLastCalledWith("s2"),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Previous" }));
  });

  it("is read only for viewers", async () => {
    auth.useAuthSession.mockReturnValue(session("member"));
    renderWithProviders(<SchedulesPage />);
    expect(await screen.findByText("Nightly")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("form")).toBeNull();
  });

  it("shows an empty list", async () => {
    api.listSchedules.mockResolvedValue({ items: [] });
    renderWithProviders(<SchedulesPage />);
    expect(await screen.findByText("No schedules")).toBeInTheDocument();
  });
});
