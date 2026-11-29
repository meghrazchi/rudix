import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createPromptTemplateDraft: vi.fn(),
  getPromptTemplate: vi.fn(),
  listPromptTemplateEvalResults: vi.fn(),
  listPromptTemplates: vi.fn(),
  previewPromptTemplate: vi.fn(),
  publishPromptTemplateVersion: vi.fn(),
  rollbackPromptTemplate: vi.fn(),
  submitPromptTemplateVersionForReview: vi.fn(),
  updatePromptTemplateVersion: vi.fn(),
}));
const auth = vi.hoisted(() => ({ role: "admin" as string | null }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: auth.role ? { role: auth.role } : null,
    },
  }),
}));
vi.mock("@/lib/api/prompt-templates", () => ({
  createPromptTemplateDraft: (...a: unknown[]) =>
    api.createPromptTemplateDraft(...a),
  getPromptTemplate: (...a: unknown[]) => api.getPromptTemplate(...a),
  listPromptTemplateEvalResults: (...a: unknown[]) =>
    api.listPromptTemplateEvalResults(...a),
  listPromptTemplates: (...a: unknown[]) => api.listPromptTemplates(...a),
  previewPromptTemplate: (...a: unknown[]) => api.previewPromptTemplate(...a),
  publishPromptTemplateVersion: (...a: unknown[]) =>
    api.publishPromptTemplateVersion(...a),
  rollbackPromptTemplate: (...a: unknown[]) => api.rollbackPromptTemplate(...a),
  submitPromptTemplateVersionForReview: (...a: unknown[]) =>
    api.submitPromptTemplateVersionForReview(...a),
  updatePromptTemplateVersion: (...a: unknown[]) =>
    api.updatePromptTemplateVersion(...a),
}));

import { PromptTemplatesSection } from "@/components/settings/PromptTemplatesSection";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const ID = "00000000-0000-0000-0000-000000000101";

function template(over: Record<string, unknown> = {}) {
  return {
    prompt_template_id: ID,
    organization_id: "00000000-0000-0000-0000-000000000001",
    template_key: "answer_generation",
    name: "Answer Generation",
    description: "Generates grounded answers.",
    category: "rag",
    latest_version_number: 1,
    active_version_number: 1,
    active_version_id: null,
    active_state: "published",
    active_published_at: null,
    eval_run_count: 3,
    created_by_id: null,
    updated_by_id: null,
    created_at: "2026-06-01T08:00:00Z",
    updated_at: "2026-06-01T08:00:00Z",
    ...over,
  };
}

function version(over: Record<string, unknown> = {}) {
  return {
    version_id: "00000000-0000-0000-0000-000000000201",
    prompt_template_id: ID,
    template_key: "answer_generation",
    version_number: 1,
    state: "published",
    is_active: true,
    content: "Answer with {{ question }}.",
    variables: [{ name: "question", required: true }],
    variable_schema: { type: "object" },
    preview_context: { question: "What?" },
    change_note: "System default",
    source_version_number: null,
    created_by_id: null,
    reviewed_by_id: null,
    published_by_id: null,
    reviewed_at: null,
    published_at: "2026-06-01T08:00:00Z",
    created_at: "2026-06-01T08:00:00Z",
    updated_at: "2026-06-01T08:00:00Z",
    ...over,
  };
}

function draft(over: Record<string, unknown> = {}) {
  return version({
    version_id: "00000000-0000-0000-0000-000000000202",
    version_number: 2,
    state: "draft",
    is_active: false,
    change_note: null,
    published_at: null,
    ...over,
  });
}

function detail(versions: unknown[], active: unknown | null = versions[0]) {
  return {
    template: template(),
    active_version: active,
    versions: {
      prompt_template_id: ID,
      template_key: "answer_generation",
      items: versions,
      total: versions.length,
    },
    eval_results: null,
  };
}

function evalRuns(items: unknown[]) {
  return {
    prompt_template_id: ID,
    template_key: "answer_generation",
    version_number: 1,
    items,
    total: items.length,
    limit: 20,
    offset: 0,
  };
}

function run(over: Record<string, unknown> = {}) {
  return {
    evaluation_run_id: "00000000-0000-0000-0000-000000000301",
    evaluation_set_id: "00000000-0000-0000-0000-000000000401",
    run_name: "Regression",
    status: "completed",
    summary: { overall_score: 0.9 },
    created_at: "2026-06-01T09:00:00Z",
    updated_at: "2026-06-01T09:00:00Z",
    started_at: null,
    completed_at: null,
    ...over,
  };
}

function serverError(status = 500) {
  return normalizeApiError({ status, payload: {} });
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  auth.role = "admin";
  api.listPromptTemplates.mockResolvedValue({
    items: [template()],
    total: 1,
    limit: 50,
    offset: 0,
  });
  api.getPromptTemplate.mockResolvedValue(detail([version()]));
  api.listPromptTemplateEvalResults.mockResolvedValue(evalRuns([]));
});

async function loaded() {
  renderWithProviders(<PromptTemplatesSection />);
  const content = await screen.findByLabelText("Prompt Content");
  await waitFor(() => expect(content).not.toHaveValue(""));
}

describe("list and detail states", () => {
  it("treats a missing session as restricted", () => {
    auth.role = null;
    renderWithProviders(<PromptTemplatesSection />);
    expect(screen.getByText("Prompt templates restricted")).toBeInTheDocument();
  });

  it("shows loading, error with retry, and empty template lists", async () => {
    api.listPromptTemplates.mockReturnValueOnce(new Promise(() => undefined));
    const first = renderWithProviders(<PromptTemplatesSection />);
    expect(screen.getByText("Loading prompt templates...")).toBeInTheDocument();
    first.unmount();

    api.listPromptTemplates.mockRejectedValueOnce(serverError());
    renderWithProviders(<PromptTemplatesSection />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByLabelText("Prompt Content")).toBeInTheDocument();
  });

  it("shows an empty state without templates", async () => {
    api.listPromptTemplates.mockResolvedValue({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    renderWithProviders(<PromptTemplatesSection />);
    expect(
      await screen.findByText("No prompt templates found."),
    ).toBeInTheDocument();
  });

  it("shows detail loading and error with retry", async () => {
    api.getPromptTemplate.mockReturnValueOnce(new Promise(() => undefined));
    const first = renderWithProviders(<PromptTemplatesSection />);
    expect(
      await screen.findByText("Loading prompt detail..."),
    ).toBeInTheDocument();
    first.unmount();

    api.getPromptTemplate.mockRejectedValueOnce(serverError());
    renderWithProviders(<PromptTemplatesSection />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByLabelText("Prompt Content")).toBeInTheDocument();
  });

  it("asks to select a template when there is no version to show", async () => {
    api.getPromptTemplate.mockResolvedValue(detail([], null));
    renderWithProviders(<PromptTemplatesSection />);
    expect(
      await screen.findByText("Select a prompt template."),
    ).toBeInTheDocument();
  });

  it("falls back to the first version when there is no active version", async () => {
    api.getPromptTemplate.mockResolvedValue(
      detail([draft({ change_note: "first draft" })], null),
    );
    await loaded();
    expect(screen.getByLabelText("Change Note")).toHaveValue("first draft");
  });

  it("lists templates and switches the selected template", async () => {
    api.listPromptTemplates.mockResolvedValue({
      items: [
        template(),
        template({
          prompt_template_id: "00000000-0000-0000-0000-000000000102",
          template_key: "summarization",
          description: null,
          active_version_number: null,
          eval_run_count: 0,
        }),
      ],
      total: 2,
      limit: 50,
      offset: 0,
    });
    await loaded();
    expect(screen.getByText("v-")).toBeInTheDocument();
    expect(
      screen.getByText("3 eval runs on active version"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Summarization/ }));
    await waitFor(() =>
      expect(api.getPromptTemplate).toHaveBeenCalledWith("summarization"),
    );
  });
});

describe("eval impact", () => {
  it("shows loading, error with retry and empty states", async () => {
    api.listPromptTemplateEvalResults.mockReturnValueOnce(
      new Promise(() => undefined),
    );
    const first = renderWithProviders(<PromptTemplatesSection />);
    expect(
      await screen.findByText("Loading eval results..."),
    ).toBeInTheDocument();
    first.unmount();

    api.listPromptTemplateEvalResults.mockRejectedValueOnce(serverError());
    renderWithProviders(<PromptTemplatesSection />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(
      await screen.findByText("No eval runs for this version."),
    ).toBeInTheDocument();
  });

  it("summarises runs with the available score", async () => {
    api.listPromptTemplateEvalResults.mockResolvedValue(
      evalRuns([
        run(),
        run({
          evaluation_run_id: "00000000-0000-0000-0000-000000000302",
          run_name: null,
          summary: null,
          status: "queued",
        }),
        run({
          evaluation_run_id: "00000000-0000-0000-0000-000000000303",
          run_name: "Relevance",
          summary: { answer_relevance_score: 0.5 },
        }),
        run({
          evaluation_run_id: "00000000-0000-0000-0000-000000000304",
          run_name: "Other",
          summary: { note: "n/a" },
        }),
      ]),
    );
    await loaded();
    expect(await screen.findByText("completed · 0.90")).toBeInTheDocument();
    expect(screen.getByText("Untitled run")).toBeInTheDocument();
    expect(screen.getByText("queued · No summary")).toBeInTheDocument();
    expect(screen.getByText("completed · 0.50")).toBeInTheDocument();
    expect(screen.getByText("completed · Summary ready")).toBeInTheDocument();
  });
});

describe("versions and rollback", () => {
  it("shows an empty timeline when the detail has no versions but an active one", async () => {
    api.getPromptTemplate.mockResolvedValue(detail([], version()));
    await loaded();
    expect(screen.getByText("No versions found.")).toBeInTheDocument();
  });

  it("shows version metadata, states and selects a version", async () => {
    api.getPromptTemplate.mockResolvedValue(
      detail([
        version(),
        draft({ change_note: "tweak" }),
        draft({
          version_id: "00000000-0000-0000-0000-000000000203",
          version_number: 3,
          state: "review",
        }),
        version({
          version_id: "00000000-0000-0000-0000-000000000204",
          version_number: 0 + 4,
          is_active: false,
        }),
      ]),
    );
    await loaded();
    expect(screen.getByText(/· tweak/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Version 2"));
    await waitFor(() =>
      expect(screen.getByLabelText("Change Note")).toHaveValue("tweak"),
    );
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Submit review" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByText("Version 3"));
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Submit review" }),
      ).toBeNull(),
    );
    expect(screen.getByRole("button", { name: "Publish" })).toBeInTheDocument();
  });

  it("rolls back to an older published version and reports errors", async () => {
    api.getPromptTemplate.mockResolvedValue(
      detail([
        version({ is_active: true }),
        version({
          version_id: "00000000-0000-0000-0000-000000000205",
          version_number: 5,
          is_active: false,
        }),
      ]),
    );
    api.rollbackPromptTemplate.mockResolvedValueOnce(
      version({ version_number: 5 }),
    );
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Rollback" }));
    await waitFor(() =>
      expect(api.rollbackPromptTemplate).toHaveBeenCalledWith(
        "answer_generation",
        {
          version_number: 5,
          change_note: "Rollback to version 5",
        },
      ),
    );

    api.rollbackPromptTemplate.mockRejectedValueOnce(serverError());
    fireEvent.click(screen.getByRole("button", { name: "Rollback" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });
});

describe("rollback feedback", () => {
  // Regression: rolling back selects the new version, and the effect that
  // reloads the editor used to clear the feedback straight away, so the
  // success message was never visible.
  it("keeps the rollback success message visible", async () => {
    api.getPromptTemplate.mockResolvedValue(
      detail([
        version(),
        version({
          version_id: "00000000-0000-0000-0000-000000000205",
          version_number: 5,
          is_active: false,
        }),
      ]),
    );
    api.rollbackPromptTemplate.mockResolvedValue(
      version({ version_number: 5 }),
    );
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Rollback" }));
    await waitFor(() => expect(api.rollbackPromptTemplate).toHaveBeenCalled());
    expect(
      await screen.findByText("Prompt rolled back.", {}, { timeout: 500 }),
    ).toBeInTheDocument();
  });

  it("clears the feedback when the user selects another version", async () => {
    api.getPromptTemplate.mockResolvedValue(
      detail([
        version(),
        version({
          version_id: "00000000-0000-0000-0000-000000000205",
          version_number: 5,
          is_active: false,
        }),
      ]),
    );
    api.rollbackPromptTemplate.mockResolvedValue(
      version({ version_number: 5 }),
    );
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Rollback" }));
    expect(await screen.findByText("Prompt rolled back.")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Version 1"));
    await waitFor(() =>
      expect(screen.queryByText("Prompt rolled back.")).toBeNull(),
    );
  });
});

describe("published versions are immutable", () => {
  it("disables editing and hides save, review and publish", async () => {
    await loaded();
    expect(screen.getByLabelText("Prompt Content")).toBeDisabled();
    expect(screen.getByLabelText("Variables")).toBeDisabled();
    expect(screen.getByLabelText("Schema")).toBeDisabled();
    expect(screen.getByLabelText("Fake Context")).toBeEnabled();
    expect(
      screen.getByText(/Published prompt versions are immutable/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Submit review" })).toBeNull();
  });
});

describe("draft actions", () => {
  beforeEach(() => {
    api.getPromptTemplate.mockResolvedValue(detail([draft(), version()]));
  });

  it("saves a draft with parsed JSON and the edited content", async () => {
    api.updatePromptTemplateVersion.mockResolvedValue(draft());
    await loaded();
    fireEvent.change(screen.getByLabelText("Prompt Content"), {
      target: { value: "New content" },
    });
    fireEvent.change(screen.getByLabelText("Change Note"), {
      target: { value: "edited" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.updatePromptTemplateVersion).toHaveBeenCalled(),
    );
    expect(api.updatePromptTemplateVersion).toHaveBeenCalledWith(
      "answer_generation",
      2,
      {
        content: "New content",
        variables: [{ name: "question", required: true }],
        variable_schema: { type: "object" },
        preview_context: { question: "What?" },
        change_note: "edited",
      },
    );
    expect(
      await screen.findByText("Prompt version saved."),
    ).toBeInTheDocument();
  });

  it("sends a null change note when it is cleared", async () => {
    api.updatePromptTemplateVersion.mockResolvedValue(draft());
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.updatePromptTemplateVersion).toHaveBeenCalled(),
    );
    expect(
      api.updatePromptTemplateVersion.mock.calls[0][2].change_note,
    ).toBeNull();
  });

  it("validates schema, context and variable definitions before saving or previewing", async () => {
    await loaded();
    fireEvent.change(screen.getByLabelText("Schema"), {
      target: { value: "{bad" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText("Variable schema must be valid JSON."),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Schema"), {
      target: { value: "{}" },
    });
    fireEvent.change(screen.getByLabelText("Fake Context"), {
      target: { value: "nope" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(
      await screen.findByText("Preview context must be valid JSON."),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Variables"), {
      target: { value: '[{"name":"1bad"}]' },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText(
        "Variables must be an array of variable definitions.",
      ),
    ).toBeInTheDocument();
    expect(api.updatePromptTemplateVersion).not.toHaveBeenCalled();
    expect(api.previewPromptTemplate).not.toHaveBeenCalled();
  });

  it("shows API errors from saving", async () => {
    api.updatePromptTemplateVersion.mockRejectedValue(serverError());
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("shows a generic message for non-Error save and preview failures", async () => {
    api.updatePromptTemplateVersion.mockRejectedValueOnce("plain failure");
    api.previewPromptTemplate.mockRejectedValueOnce({ weird: true });
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await waitFor(() =>
      expect(api.previewPromptTemplate).toHaveBeenCalledTimes(1),
    );
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("publishes with a null change note when none was entered", async () => {
    api.publishPromptTemplateVersion.mockResolvedValue(draft());
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() =>
      expect(api.publishPromptTemplateVersion).toHaveBeenCalledWith(
        "answer_generation",
        2,
        { change_note: null },
      ),
    );
  });

  it("shows a dash when the template has no active version number", async () => {
    api.getPromptTemplate.mockResolvedValue({
      ...detail([draft()]),
      template: template({ active_version_number: null }),
    });
    await loaded();
    expect(screen.getByText(/Active version: v/)).toHaveTextContent(
      "Active version: v- · Selected: v2",
    );
  });

  it("falls back to the raw date when formatting throws", async () => {
    const spy = vi
      .spyOn(Date.prototype, "toLocaleString")
      .mockImplementation(() => {
        throw new Error("no locale");
      });
    try {
      await loaded();
      expect(
        screen.getAllByText(/2026-06-01T08:00:00Z/).length,
      ).toBeGreaterThan(0);
    } finally {
      spy.mockRestore();
    }
  });

  it("creates a draft from the selected version", async () => {
    api.createPromptTemplateDraft.mockResolvedValue(
      draft({ version_number: 3 }),
    );
    await loaded();
    fireEvent.change(screen.getByLabelText("Change Note"), {
      target: { value: "from v2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "New draft" }));
    await waitFor(() =>
      expect(api.createPromptTemplateDraft).toHaveBeenCalledWith(
        "answer_generation",
        { source_version_number: 2, change_note: "from v2" },
      ),
    );
    expect(
      await screen.findByText("Draft version created."),
    ).toBeInTheDocument();
  });

  it("shows errors when creating a draft fails", async () => {
    api.createPromptTemplateDraft.mockRejectedValue(serverError());
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "New draft" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("submits a draft for review and reports failures", async () => {
    api.submitPromptTemplateVersionForReview.mockResolvedValueOnce(draft());
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Submit review" }));
    expect(
      await screen.findByText("Version moved to review."),
    ).toBeInTheDocument();
    expect(api.submitPromptTemplateVersionForReview).toHaveBeenCalledWith(
      "answer_generation",
      2,
    );
    api.submitPromptTemplateVersionForReview.mockRejectedValueOnce(
      serverError(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Submit review" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("publishes a draft with the change note and reports failures", async () => {
    api.publishPromptTemplateVersion.mockResolvedValueOnce(draft());
    await loaded();
    fireEvent.change(screen.getByLabelText("Change Note"), {
      target: { value: "ship it" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(
      await screen.findByText("Prompt version published."),
    ).toBeInTheDocument();
    expect(api.publishPromptTemplateVersion).toHaveBeenCalledWith(
      "answer_generation",
      2,
      { change_note: "ship it" },
    );
    api.publishPromptTemplateVersion.mockRejectedValueOnce(serverError());
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("renders a preview and reports preview API errors", async () => {
    api.previewPromptTemplate.mockResolvedValueOnce({
      template_key: "answer_generation",
      version_number: 2,
      rendered_prompt: "Rendered text",
      context: {},
    });
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("Rendered text")).toBeInTheDocument();
    expect(screen.getByText("Preview rendered.")).toBeInTheDocument();
    expect(api.previewPromptTemplate.mock.calls[0][1]).toMatchObject({
      version_number: 2,
      context: { question: "What?" },
    });

    api.previewPromptTemplate.mockRejectedValueOnce(serverError());
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await waitFor(() =>
      expect(within(document.body).queryByText("Preview rendered.")).toBeNull(),
    );
  });
});
