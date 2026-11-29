import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getPromptTemplate: vi.fn(),
  listPromptTemplateEvalResults: vi.fn(),
  listPromptTemplates: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/prompt-templates", () => ({
  createPromptTemplateDraft: vi.fn(),
  getPromptTemplate: (...a: unknown[]) => api.getPromptTemplate(...a),
  listPromptTemplateEvalResults: (...a: unknown[]) =>
    api.listPromptTemplateEvalResults(...a),
  listPromptTemplates: (...a: unknown[]) => api.listPromptTemplates(...a),
  previewPromptTemplate: vi.fn(),
  publishPromptTemplateVersion: vi.fn(),
  rollbackPromptTemplate: vi.fn(),
  submitPromptTemplateVersionForReview: vi.fn(),
  updatePromptTemplateVersion: vi.fn(),
}));

import { PromptTemplatesSection } from "@/components/settings/PromptTemplatesSection";
import { renderWithProviders } from "@/test/render";

const ID = "00000000-0000-0000-0000-000000000101";

describe("PromptTemplatesSection version dates", () => {
  it("labels a version without any timestamp as not published", async () => {
    const template = {
      prompt_template_id: ID,
      organization_id: "00000000-0000-0000-0000-000000000001",
      template_key: "answer_generation",
      name: "Answer Generation",
      description: "Generates grounded answers.",
      category: "rag",
      latest_version_number: 1,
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
    const version = {
      version_id: "00000000-0000-0000-0000-000000000201",
      prompt_template_id: ID,
      template_key: "answer_generation",
      version_number: 1,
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
      created_at: null,
      updated_at: "2026-06-01T08:00:00Z",
    };
    api.listPromptTemplates.mockResolvedValue({
      items: [template],
      total: 1,
      limit: 50,
      offset: 0,
    });
    api.getPromptTemplate.mockResolvedValue({
      template,
      active_version: null,
      versions: {
        prompt_template_id: ID,
        template_key: "answer_generation",
        items: [version],
        total: 1,
      },
      eval_results: null,
    });
    api.listPromptTemplateEvalResults.mockResolvedValue({
      prompt_template_id: ID,
      template_key: "answer_generation",
      version_number: 1,
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
    });

    renderWithProviders(<PromptTemplatesSection />);

    expect(await screen.findByText("Not published")).toBeInTheDocument();
  });
});
