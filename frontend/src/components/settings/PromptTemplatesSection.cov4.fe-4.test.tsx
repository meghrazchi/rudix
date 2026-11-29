import { onlineManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/prompt-templates", () => api);

import { PromptTemplatesSection } from "@/components/settings/PromptTemplatesSection";
import { renderWithProviders } from "@/test/render";

const ORG = "00000000-0000-0000-0000-000000000001";

function template(key: string, name: string, id: string) {
  return {
    prompt_template_id: id,
    organization_id: ORG,
    template_key: key,
    name,
    description: `${name} description.`,
    category: "rag",
    latest_version_number: 2,
    active_version_number: null,
    active_version_id: null,
    active_state: null,
    active_published_at: null,
    eval_run_count: 0,
    created_by_id: null,
    updated_by_id: null,
    created_at: "2026-06-01T08:00:00Z",
    updated_at: "2026-06-01T08:00:00Z",
  };
}

const answer = template(
  "answer_generation",
  "Answer Generation",
  "00000000-0000-0000-0000-000000000101",
);
const summary = template(
  "summarization",
  "Summaries",
  "00000000-0000-0000-0000-000000000102",
);

const version = {
  version_id: "00000000-0000-0000-0000-000000000201",
  prompt_template_id: answer.prompt_template_id,
  template_key: "answer_generation",
  version_number: 2,
  state: "draft",
  is_active: false,
  content: "Answer with {{ question }}.",
  variables: [],
  variable_schema: {},
  preview_context: {},
  change_note: null,
  source_version_number: null,
  created_by_id: null,
  reviewed_by_id: null,
  published_by_id: null,
  reviewed_at: null,
  published_at: null,
  created_at: "2026-06-01T08:00:00Z",
  updated_at: "2026-06-01T08:00:00Z",
};

// Click an action while offline (the mutation pauses), switch to a template
// whose detail cannot load yet, then reconnect.
async function clickThenSwitchTemplate(action: string) {
  renderWithProviders(<PromptTemplatesSection />);
  const button = await screen.findByRole("button", { name: action });

  act(() => onlineManager.setOnline(false));
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Summarization"));
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: action }),
    ).not.toBeInTheDocument(),
  );
  await act(async () => {
    onlineManager.setOnline(true);
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  api.listPromptTemplates.mockResolvedValue({
    items: [answer, summary],
    total: 2,
    limit: 50,
    offset: 0,
  });
  api.getPromptTemplate.mockImplementation((key: string) =>
    key === "answer_generation"
      ? Promise.resolve({
          template: answer,
          active_version: null,
          versions: {
            prompt_template_id: answer.prompt_template_id,
            template_key: key,
            items: [version],
            total: 1,
          },
          eval_results: null,
        })
      : new Promise(() => {}),
  );
  api.listPromptTemplateEvalResults.mockResolvedValue({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  for (const mock of [
    api.createPromptTemplateDraft,
    api.updatePromptTemplateVersion,
    api.submitPromptTemplateVersionForReview,
    api.publishPromptTemplateVersion,
  ]) {
    mock.mockResolvedValue(version);
  }
});

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("PromptTemplatesSection actions queued while offline", () => {
  it("creates the draft from the clicked version", async () => {
    await clickThenSwitchTemplate("New draft");

    await waitFor(() =>
      expect(api.createPromptTemplateDraft).toHaveBeenCalled(),
    );
    expect(api.createPromptTemplateDraft).toHaveBeenCalledWith(
      "answer_generation",
      { source_version_number: 2, change_note: null },
    );
  });

  it("saves the clicked version", async () => {
    await clickThenSwitchTemplate("Save");

    await waitFor(() =>
      expect(api.updatePromptTemplateVersion).toHaveBeenCalled(),
    );
    expect(api.updatePromptTemplateVersion).toHaveBeenCalledWith(
      "answer_generation",
      2,
      expect.anything(),
    );
  });

  it("submits the clicked version for review", async () => {
    await clickThenSwitchTemplate("Submit review");

    await waitFor(() =>
      expect(api.submitPromptTemplateVersionForReview).toHaveBeenCalled(),
    );
    expect(api.submitPromptTemplateVersionForReview).toHaveBeenCalledWith(
      "answer_generation",
      2,
    );
  });

  it("publishes the clicked version", async () => {
    await clickThenSwitchTemplate("Publish");

    await waitFor(() =>
      expect(api.publishPromptTemplateVersion).toHaveBeenCalled(),
    );
    expect(api.publishPromptTemplateVersion).toHaveBeenCalledWith(
      "answer_generation",
      2,
      { change_note: null },
    );
  });
});
