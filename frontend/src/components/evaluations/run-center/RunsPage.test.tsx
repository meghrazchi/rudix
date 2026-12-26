import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";

import { RunEstimate } from "./RunEstimate";
import { RunsPage } from "./RunsPage";
import { apiError, RUN_ID, session, SET_ID } from "./test-support";

const api = vi.hoisted(() => ({
  listRuns: vi.fn(),
  dryRun: vi.fn(),
  startRun: vi.fn(),
}));
const datasets = vi.hoisted(() => ({
  listEvaluationSets: vi.fn(),
  listDatasetVersions: vi.fn(),
}));
const profiles = vi.hoisted(() => ({ listChunkingProfiles: vi.fn() }));
const auth = vi.hoisted(() => ({ useAuthSession: vi.fn() }));
const push = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/evaluation-runs", () => api);
vi.mock("@/lib/api/evaluations", () => datasets);
vi.mock("@/lib/api/chunking-profiles", () => profiles);
vi.mock("@/lib/use-auth-session", () => auth);
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const row = {
  evaluation_run_id: RUN_ID,
  evaluation_set_id: SET_ID,
  run_name: "Nightly",
  status: "running",
  created_at: "2026-01-01T00:00:00Z",
  progress: { items_total: 4, items_done: 1 },
  totals: { cost_usd: 0.5 },
};

beforeEach(() => {
  vi.clearAllMocks();
  auth.useAuthSession.mockReturnValue(session("owner"));
  datasets.listEvaluationSets.mockResolvedValue({
    items: [{ evaluation_set_id: SET_ID, name: "Policies" }],
  });
  datasets.listDatasetVersions.mockResolvedValue({
    items: [{ version_id: "v1", version_number: 3 }],
  });
  profiles.listChunkingProfiles.mockResolvedValue({
    profiles: [{ profile_id: "p1", name: "Small chunks" }],
  });
  api.listRuns.mockResolvedValue({
    items: [
      row,
      {
        ...row,
        evaluation_run_id: "bbbbbbbb-0000",
        evaluation_set_id: "cccccccc-0000",
        run_name: null,
        progress: null,
        totals: null,
      },
    ],
    total: 45,
  });
});

describe("RunsPage", () => {
  it("lists runs, filters and pages them", async () => {
    renderWithProviders(<RunsPage />);
    expect(await screen.findByText("Nightly")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
    expect(screen.getByText("bbbbbbbb")).toBeInTheDocument();
    expect(screen.getByText("cccccccc")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.listRuns).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      ),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Previous" }));
    fireEvent.change(screen.getByLabelText("Status"), {
      target: { value: "failed" },
    });
    fireEvent.change(screen.getByLabelText("Dataset"), {
      target: { value: SET_ID },
    });
    await waitFor(() =>
      expect(api.listRuns).toHaveBeenLastCalledWith(
        expect.objectContaining({
          status: "failed",
          evaluation_set_id: SET_ID,
          offset: 0,
        }),
      ),
    );
  });

  it("shows empty, forbidden and rate limited states", async () => {
    auth.useAuthSession.mockReturnValue(session("viewer"));
    api.listRuns.mockResolvedValueOnce({ items: [], total: 0 });
    const first = renderWithProviders(<RunsPage />);
    expect(await screen.findByText("No runs yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start run" })).toBeNull();
    first.unmount();

    api.listRuns.mockRejectedValueOnce(apiError(403));
    const second = renderWithProviders(<RunsPage />);
    expect(await screen.findAllByText(/permission|access/i)).not.toHaveLength(
      0,
    );
    second.unmount();

    api.listRuns.mockRejectedValueOnce(apiError(429));
    renderWithProviders(<RunsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
  });

  it("estimates and starts a run once per settings", async () => {
    api.dryRun.mockResolvedValue({
      items: 8,
      questions: 4,
      estimate: {
        input_tokens: 100,
        output_tokens: 50,
        cost_usd_low: 0.1,
        cost_usd_high: 0.2,
      },
      max_cost_usd: 2,
      draft: true,
      engine_v2: false,
      within_item_limit: false,
      judge: {
        provider: "openai",
        model: "m",
        blocked: true,
        same_model_as_answer: true,
      },
    });
    api.startRun.mockResolvedValue({ evaluation_run_id: RUN_ID });
    renderWithProviders(<RunsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Start run" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(
      await screen.findByText("This field is required"),
    ).toBeInTheDocument();

    await screen.findByRole("option", { name: "Small chunks" });
    const field = (label: string) =>
      within(dialog).getByLabelText(
        new RegExp(
          `^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}${label === "Dataset" ? "(?! version)" : ""}`,
        ),
      );
    const select = (label: string, value: string) =>
      fireEvent.change(field(label), { target: { value } });
    select("Dataset", SET_ID);
    await screen.findByRole("option", { name: "3" });
    select("Dataset version", "3");
    select("Executor", "chat_pipeline");
    select("Split", "test");
    select("Run name", "mine");
    select("Trials per question", "2");
    select("Top K", "5");
    select("Cost limit (USD)", "2");
    select("Judge model", "judge-1");
    for (const label of [
      "Faithfulness",
      "Answer relevance",
      "Correctness",
      "Rerank results",
      "Allow a draft dataset",
    ]) {
      fireEvent.click(field(label));
    }
    const targets = field("Chunking profiles to compare") as HTMLSelectElement;
    targets.options[0].selected = true;
    fireEvent.change(targets);

    fireEvent.click(screen.getByRole("button", { name: "Estimate" }));
    expect(
      await screen.findByText("8 items from 4 questions"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Cost between $0.1000 and $0.2000"),
    ).toBeInTheDocument();
    expect(screen.getByText(/blocked by the provider policy/)).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/evaluations/runs/${RUN_ID}`),
    );
    const [setId, options, key] = api.startRun.mock.calls[0];
    expect(setId).toBe(SET_ID);
    expect(options).toEqual({
      rerank: false,
      run_name: "mine",
      dataset_version: 3,
      executor: "chat_pipeline",
      split: "test",
      trials: 2,
      top_k: 5,
      max_cost_usd: 2,
      allow_draft: true,
      metric_options: {
        faithfulness: true,
        answer_relevance: true,
        correctness: true,
        judge_model_name: "judge-1",
      },
      comparison_targets: [{ chunking_profile_id: "p1" }],
    });
    expect(key).toMatch(/^ui-/);
  });

  it("shows an unpriced estimate and a translated refusal", async () => {
    api.dryRun.mockResolvedValue({
      items: 1,
      questions: 1,
      estimate: { unpriced: true },
      draft: false,
      engine_v2: true,
      within_item_limit: true,
      judge: {
        provider: "openai",
        model: "m",
        blocked: false,
        same_model_as_answer: false,
      },
    });
    api.startRun.mockRejectedValue(apiError(422, "cost_limit_unpriced_model"));
    renderWithProviders(<RunsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Start run" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("option", { name: "Policies" });
    fireEvent.change(within(dialog).getByLabelText(/^Dataset(?! version)/), {
      target: { value: SET_ID },
    });
    fireEvent.click(screen.getByRole("button", { name: "Estimate" }));
    expect(await screen.findByText(/Cost unknown/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(
      await screen.findByText(
        "A cost limit cannot be enforced: a model has no price",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("leaves out the judge when the run has none", () => {
    renderWithProviders(
      <RunEstimate
        result={
          {
            items: 1,
            questions: 1,
            estimate: {},
            engine_v2: true,
            within_item_limit: true,
          } as never
        }
      />,
    );
    expect(screen.queryByText(/Judge:/)).toBeNull();
  });
});
