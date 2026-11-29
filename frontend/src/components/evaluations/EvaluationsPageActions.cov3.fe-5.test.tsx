import { act, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EvaluationsPage } from "@/components/evaluations/EvaluationsPage";
import type { DatasetBuilderPanel } from "@/components/evaluations/dataset-builder";
import type {
  CreateEvaluationSetDialog,
  StartEvaluationRunDialog,
} from "@/components/evaluations/evaluation-dialogs";
import type { EvaluationSetsSection } from "@/components/evaluations/evaluation-sets-section";
import type {
  EvaluationInsightsRow,
  EvaluationSetsOverviewTable,
  EvaluationsPageHeader,
} from "@/components/evaluations/evaluation-ui";
import { ApiClientError } from "@/lib/api/errors";
import type { EvaluationSetListResponse } from "@/lib/api/evaluations";
import { renderWithProviders } from "@/test/render";

type Captured = {
  header: ComponentProps<typeof EvaluationsPageHeader>;
  overview: ComponentProps<typeof EvaluationSetsOverviewTable>;
  insights: ComponentProps<typeof EvaluationInsightsRow>;
  create: ComponentProps<typeof CreateEvaluationSetDialog>;
  run: ComponentProps<typeof StartEvaluationRunDialog>;
  sets: ComponentProps<typeof EvaluationSetsSection>;
  builder: ComponentProps<typeof DatasetBuilderPanel>;
};

const captured = vi.hoisted(() => ({}) as Record<string, unknown>);
const overlays = vi.hoisted(() => [] as Array<{ onClose?: unknown }>);
const auth = vi.hoisted(() => ({ role: "owner" }));
const push = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({
  listEvaluationSets: vi.fn(),
  listEvaluationQuestions: vi.fn(),
  createEvaluationSet: vi.fn(),
  createEvaluationQuestion: vi.fn(),
  runEvaluation: vi.fn(),
}));

function props<K extends keyof Captured>(key: K): Captured[K] {
  return captured[key] as Captured[K];
}

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push }),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: auth.role } },
  }),
}));

vi.mock("@/lib/use-overlay-focus", () => ({
  useOverlayFocus: (options: { onClose?: unknown }) => {
    overlays.push(options);
  },
}));

vi.mock("@/components/evaluations/evaluation-ui", async (importOriginal) => {
  const actual =
    await importOriginal<
      typeof import("@/components/evaluations/evaluation-ui")
    >();
  const record = (key: string) => (input: unknown) => {
    captured[key] = input;
    return null;
  };
  return {
    ...actual,
    EvaluationsPageHeader: record("header"),
    EvaluationSetsOverviewTable: record("overview"),
    EvaluationInsightsRow: record("insights"),
    EvaluationKpiGrid: () => null,
    RecentRunsPanel: () => null,
    EvaluationRunsFilterBar: () => null,
    EvaluationRunsTable: () => null,
    RunsTableSkeleton: () => null,
  };
});
vi.mock("@/components/evaluations/evaluation-dialogs", () => ({
  CreateEvaluationSetDialog: (input: unknown) => {
    captured.create = input;
    return null;
  },
  StartEvaluationRunDialog: (input: unknown) => {
    captured.run = input;
    return null;
  },
}));
vi.mock("@/components/evaluations/evaluation-sets-section", () => ({
  EvaluationSetsSection: (input: unknown) => {
    captured.sets = input;
    return null;
  },
}));
vi.mock("@/components/evaluations/dataset-builder", () => ({
  DatasetBuilderPanel: (input: unknown) => {
    captured.builder = input;
    return null;
  },
}));
vi.mock("@/components/onboarding/OnboardingCtaBanner", () => ({
  OnboardingCtaBanner: () => null,
}));

vi.mock("@/lib/api/evaluations", () => ({
  listEvaluationSets: () => api.listEvaluationSets(),
  listEvaluationQuestions: () => api.listEvaluationQuestions(),
  createEvaluationSet: (input: unknown) => api.createEvaluationSet(input),
  createEvaluationQuestion: (setId: string, input: unknown) =>
    api.createEvaluationQuestion(setId, input),
  runEvaluation: (input: unknown) => api.runEvaluation(input),
  getEvaluationRun: () => new Promise(() => undefined),
}));
vi.mock("@/lib/api/documents", () => ({
  listDocuments: () => new Promise(() => undefined),
}));
vi.mock("@/lib/api/chunking-profiles", () => ({
  listChunkingProfiles: () => new Promise(() => undefined),
}));
vi.mock("@/lib/api/model-profiles", () => ({
  listModelProfiles: () => new Promise(() => undefined),
}));

function setList(ids: string[]): EvaluationSetListResponse {
  return {
    items: ids.map((id) => ({
      evaluation_set_id: id,
      name: `Name ${id}`,
      description: null,
      question_count: 1,
      status: "active",
      version: 1,
      scope: {},
      created_at: "2026-05-16T10:00:00Z",
      updated_at: "2026-05-16T10:00:00Z",
    })),
    total: ids.length,
    limit: 100,
    offset: 0,
  };
}

function apiError(status: number, userMessage: string): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

async function renderPage(): Promise<void> {
  renderWithProviders(<EvaluationsPage />);
  await waitFor(() => expect(props("sets").selectedSetId).toBe("set-1"));
}

beforeEach(() => {
  localStorage.clear();
  push.mockReset();
  auth.role = "owner";
  overlays.length = 0;
  Object.keys(captured).forEach((key) => delete captured[key]);
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listEvaluationSets.mockResolvedValue(setList(["set-1", "set-2"]));
  api.listEvaluationQuestions.mockResolvedValue({ items: [], total: 0 });
});

describe("EvaluationsPage create set dialog", () => {
  it("opens from the header and table and closes on request or escape", async () => {
    await renderPage();

    act(() => props("header").onCreateSet());
    expect(props("create").isOpen).toBe(true);
    act(() => props("create").onClose());
    expect(props("create").isOpen).toBe(false);

    act(() => props("overview").onCreateSet());
    expect(props("create").isOpen).toBe(true);
    // the page registers the run dialog first, then the create-set dialog
    act(() => (overlays.at(-1)!.onClose as () => void)());
    expect(props("create").isOpen).toBe(false);
  });

  it("requires a name, then creates and selects the new set", async () => {
    api.createEvaluationSet.mockResolvedValue({ evaluation_set_id: "set-3" });
    await renderPage();
    act(() => props("header").onCreateSet());

    act(() => props("create").onNameChange("   "));
    act(() => props("create").onSubmit());
    expect(props("create").error).toBe("Set name is required.");
    expect(api.createEvaluationSet).not.toHaveBeenCalled();

    api.listEvaluationSets.mockResolvedValue(
      setList(["set-1", "set-2", "set-3"]),
    );
    act(() => props("create").onNameChange(" Release gate "));
    act(() => props("create").onDescriptionChange(" nightly "));
    act(() => props("create").onSubmit());

    await waitFor(() => expect(props("sets").selectedSetId).toBe("set-3"));
    expect(api.createEvaluationSet).toHaveBeenCalledWith({
      name: "Release gate",
      description: "nightly",
    });
    expect(props("create")).toMatchObject({
      isOpen: false,
      name: "",
      description: "",
      error: null,
    });
  });

  it("shows a failed create and ignores close while submitting", async () => {
    api.createEvaluationSet.mockRejectedValueOnce(
      apiError(409, "Name already used."),
    );
    await renderPage();
    act(() => props("header").onCreateSet());
    act(() => props("create").onNameChange("Gate"));
    act(() => props("create").onSubmit());
    await waitFor(() =>
      expect(props("create").error).toBe("Name already used."),
    );
    expect(api.createEvaluationSet).toHaveBeenCalledWith({
      name: "Gate",
      description: null,
    });

    api.createEvaluationSet.mockReturnValue(new Promise(() => undefined));
    act(() => props("create").onSubmit());
    await waitFor(() => expect(props("create").isSubmitting).toBe(true));
    act(() => props("create").onClose());
    expect(props("create").isOpen).toBe(true);
  });

  it("refuses creation for a member", async () => {
    auth.role = "member";
    await renderPage();
    act(() => props("create").onSubmit());

    expect(props("create").error).toBe(
      "Only owners and admins can create evaluation sets.",
    );
    expect(api.createEvaluationSet).not.toHaveBeenCalled();
  });
});

describe("EvaluationsPage run dialog", () => {
  it("sends the configured run and navigates to it", async () => {
    api.runEvaluation.mockResolvedValue({ evaluation_run_id: "run 9" });
    await renderPage();
    act(() => props("insights").onTriggerRun());
    expect(props("run").isOpen).toBe(true);

    act(() => props("run").onTopKChange(999));
    expect(props("run").topK).toBe(50);
    act(() => props("run").onRerankChange(false));
    act(() => props("run").onModelNameChange("  model-x "));
    act(() => props("run").onModelProfileChange(" profile-1 "));
    act(() => props("run").onMetricOptionsChange('{"a":1,"b":"x","c":true}'));
    act(() => props("run").onToggleDocument("doc-1"));
    act(() => props("run").onToggleDocument("doc-2"));
    act(() => props("run").onToggleDocument("doc-1"));
    act(() => props("run").onToggleChunkingProfile("cp-1"));
    act(() => props("run").onToggleChunkingProfile("cp-2"));
    act(() => props("run").onToggleChunkingProfile("cp-2"));
    act(() =>
      props("run").onRegressionThresholdChange("retrievalHitRateMin", "0.5"),
    );
    act(() => props("run").onSubmit());

    await waitFor(() =>
      expect(push).toHaveBeenCalledWith("/evaluations/runs/run%209"),
    );
    expect(api.runEvaluation).toHaveBeenCalledWith({
      evaluation_set_id: "set-1",
      config: {
        top_k: 50,
        rerank: false,
        model_name: "model-x",
        model_profile_id: "profile-1",
        selected_document_ids: ["doc-2"],
        metric_options: { a: 1, b: "x", c: true },
        chunking_profile_id: "cp-1",
        comparison_targets: undefined,
        regression_thresholds: { retrieval_hit_rate_min: 0.5 },
      },
    });
    expect(props("run").isOpen).toBe(false);
  });

  it("compares several chunking profiles with the remaining thresholds", async () => {
    api.runEvaluation.mockResolvedValue({ evaluation_run_id: "run-2" });
    await renderPage();
    act(() => props("header").onStartRun());
    act(() => props("run").onToggleChunkingProfile("cp-1"));
    act(() => props("run").onToggleChunkingProfile("cp-2"));
    for (const [key, value] of [
      ["citationAccuracyScoreMin", "0"],
      ["faithfulnessScoreMin", "1"],
      ["maxNotFoundRate", "0.2"],
    ] as const) {
      act(() => props("run").onRegressionThresholdChange(key, value));
    }
    act(() => props("run").onSubmit());

    await waitFor(() => expect(api.runEvaluation).toHaveBeenCalled());
    const config = api.runEvaluation.mock.calls[0]![0].config;
    expect(config).toMatchObject({
      model_name: null,
      metric_options: undefined,
      chunking_profile_id: undefined,
      comparison_targets: [
        { chunking_profile_id: "cp-1" },
        { chunking_profile_id: "cp-2" },
      ],
      regression_thresholds: {
        citation_accuracy_score_min: 0,
        faithfulness_score_min: 1,
        max_not_found_rate: 0.2,
      },
    });
    expect(config.regression_thresholds).not.toHaveProperty(
      "retrieval_hit_rate_min",
    );
  });

  it.each([
    ["{bad", "Metric options must be valid JSON."],
    ["[1]", "Metric options must be a JSON object."],
    ["null", "Metric options must be a JSON object."],
    [
      '{"depth":{}}',
      'Metric option "depth" must be a string, number, or boolean.',
    ],
  ])("rejects metric options %s", async (value, message) => {
    await renderPage();
    act(() => props("header").onStartRun());
    act(() => props("run").onMetricOptionsChange(value));
    act(() => props("run").onSubmit());

    await waitFor(() => expect(props("run").error).toBe(message));
    expect(api.runEvaluation).not.toHaveBeenCalled();
  });

  it.each(["2", "-0.1", "abc"])("rejects a threshold of %s", async (value) => {
    await renderPage();
    act(() =>
      props("run").onRegressionThresholdChange("maxNotFoundRate", value),
    );
    act(() => props("run").onSubmit());

    await waitFor(() =>
      expect(props("run").error).toBe(
        "Not-found rate threshold must be a number between 0 and 1.",
      ),
    );
    expect(api.runEvaluation).not.toHaveBeenCalled();
  });

  it("limits the number of chunking profiles", async () => {
    await renderPage();
    for (let index = 0; index < 7; index += 1) {
      act(() => props("run").onToggleChunkingProfile(`cp-${index}`));
    }
    act(() => props("run").onSubmit());

    await waitFor(() =>
      expect(props("run").error).toBe(
        "Choose at most 6 chunking profiles per evaluation run.",
      ),
    );
  });

  it("explains a conflicting run and shows other failures", async () => {
    api.runEvaluation
      .mockRejectedValueOnce(apiError(409, "conflict"))
      .mockRejectedValueOnce(apiError(500, "Queue is full."));
    await renderPage();
    act(() => props("header").onStartRun());
    act(() => props("run").onSubmit());
    await waitFor(() =>
      expect(props("run").error).toMatch(/already active for this set/),
    );
    act(() => props("run").onSubmit());
    await waitFor(() => expect(props("run").error).toBe("Queue is full."));
  });

  it("ignores close while queuing and closes on escape otherwise", async () => {
    api.runEvaluation.mockReturnValue(new Promise(() => undefined));
    await renderPage();
    act(() => props("header").onStartRun());
    act(() => (overlays.at(-2)!.onClose as () => void)());
    expect(props("run").isOpen).toBe(false);

    act(() => props("header").onStartRun());
    act(() => props("run").onClose());
    expect(props("run").isOpen).toBe(false);

    act(() => props("header").onStartRun());
    act(() => props("run").onSubmit());
    await waitFor(() => expect(props("run").isSubmitting).toBe(true));
    act(() => props("run").onClose());
    expect(props("run").isOpen).toBe(true);
  });

  it("refuses a run from a member", async () => {
    auth.role = "member";
    await renderPage();
    act(() => props("run").onSubmit());

    await waitFor(() =>
      expect(props("run").error).toBe(
        "Only owner/admin can queue evaluation runs.",
      ),
    );
    expect(api.runEvaluation).not.toHaveBeenCalled();
  });

  it("needs an evaluation set for runs and questions", async () => {
    api.listEvaluationSets.mockResolvedValue(setList([]));
    renderWithProviders(<EvaluationsPage />);
    await waitFor(() => expect(props("sets").isSetsLoading).toBe(false));
    expect(props("run").setName).toBe("Selected set");

    act(() => props("run").onSubmit());
    await waitFor(() =>
      expect(props("run").error).toBe(
        "Select an evaluation set before running.",
      ),
    );
    act(() => props("sets").onAddQuestion());
    await waitFor(() =>
      expect(props("sets").addQuestionError).toBe(
        "Select an evaluation set first.",
      ),
    );
  });
});

describe("EvaluationsPage questions and dataset actions", () => {
  function draft(overrides: Partial<Captured["sets"]["addQuestionDraft"]>) {
    act(() =>
      props("sets").onAddQuestionDraftChange({
        question: "What is the SLA?",
        expectedAnswer: "",
        expectedPage: "",
        tags: "",
        ...overrides,
      }),
    );
    act(() => props("sets").onAddQuestion());
  }

  it("validates the draft before adding a question", async () => {
    await renderPage();
    draft({ question: "  " });
    await waitFor(() =>
      expect(props("sets").addQuestionError).toBe("Question is required."),
    );
    draft({ expectedPage: "0" });
    await waitFor(() =>
      expect(props("sets").addQuestionError).toBe(
        "Expected page must be a positive integer.",
      ),
    );
    expect(api.createEvaluationQuestion).not.toHaveBeenCalled();
  });

  it("adds a normalised question and clears the draft", async () => {
    api.createEvaluationQuestion.mockResolvedValue({});
    await renderPage();
    draft({ expectedPage: "4", expectedAnswer: " 99.9% ", tags: "a, a ,b," });

    await waitFor(() =>
      expect(props("sets").addQuestionDraft.question).toBe(""),
    );
    expect(api.createEvaluationQuestion).toHaveBeenCalledWith("set-1", {
      question: "What is the SLA?",
      expected_answer: "99.9%",
      expected_page_number: 4,
      expected_document_id: null,
      tags: ["a", "b"],
    });
  });

  it("keeps the draft when the API rejects the question", async () => {
    api.createEvaluationQuestion.mockRejectedValue(
      apiError(422, "Question is a duplicate."),
    );
    await renderPage();
    draft({});

    await waitFor(() =>
      expect(props("sets").addQuestionError).toBe("Question is a duplicate."),
    );
    expect(props("sets").addQuestionDraft.question).toBe("What is the SLA?");
    expect(api.createEvaluationQuestion).toHaveBeenCalledWith("set-1", {
      question: "What is the SLA?",
      expected_answer: null,
      expected_page_number: null,
      expected_document_id: null,
      tags: [],
    });
  });

  it("refreshes lists and follows dataset builder changes", async () => {
    await renderPage();
    await waitFor(() =>
      expect(api.listEvaluationQuestions).toHaveBeenCalledTimes(1),
    );

    act(() => props("sets").onRetrySets());
    await waitFor(() =>
      expect(api.listEvaluationSets).toHaveBeenCalledTimes(2),
    );
    act(() => props("sets").onRetryQuestions());
    await waitFor(() =>
      expect(api.listEvaluationQuestions).toHaveBeenCalledTimes(2),
    );
    act(() => props("builder").onRefreshSet());
    await waitFor(() =>
      expect(api.listEvaluationSets).toHaveBeenCalledTimes(3),
    );
    act(() => props("builder").onRefreshQuestions());
    await waitFor(() =>
      expect(api.listEvaluationQuestions).toHaveBeenCalledTimes(3),
    );

    act(() => props("sets").onSelectSet("set-2"));
    expect(props("builder").evaluationSet.evaluation_set_id).toBe("set-2");
    act(() => props("builder").onSetDeleted());
    expect(props("builder").evaluationSet.evaluation_set_id).toBe("set-1");
    act(() => props("builder").onSetDuplicated("set-2"));
    expect(props("builder").evaluationSet.evaluation_set_id).toBe("set-2");
  });
});
