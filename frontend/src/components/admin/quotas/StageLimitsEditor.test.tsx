import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  StageLimitsEditor,
  stageLimitsFromDraft,
} from "@/components/admin/quotas/StageLimitsEditor";
import { ApiClientError } from "@/lib/api/errors";

const mockApi = vi.hoisted(() => ({ updateStageLimits: vi.fn() }));

vi.mock("@/lib/api/quotas", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api/quotas")>();
  return {
    ...original,
    updateStageLimits: (limits: unknown) => mockApi.updateStageLimits(limits),
  };
});

function renderEditor(
  stageLimits: Record<string, boolean> | null,
  canEdit = true,
) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <StageLimitsEditor stageLimits={stageLimits} canEdit={canEdit} />
    </QueryClientProvider>,
  );
}

function policy(stageLimits: Record<string, boolean> | null) {
  return {
    organization_id: "org-1",
    limits: {},
    stage_limits: stageLimits,
    version: 2,
    updated_by_id: null,
    updated_at: "2026-11-28T00:00:00Z",
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("StageLimitsEditor", () => {
  it("starts with every stage allowed for a null policy value", () => {
    renderEditor(null);
    expect(screen.getByLabelText("Allow every stage")).toBeChecked();
    expect(screen.getByLabelText("Reranking")).toBeChecked();
    expect(screen.getByLabelText("Reranking")).toBeDisabled();
  });

  it("saves per-stage toggles", async () => {
    mockApi.updateStageLimits.mockResolvedValue(policy({ rerank: false }));
    renderEditor(null);
    await userEvent.click(screen.getByLabelText("Allow every stage"));
    await userEvent.click(screen.getByLabelText("Reranking"));
    await userEvent.click(screen.getByText("Save stage limits"));
    await waitFor(() =>
      expect(screen.getByText("Stage limits saved.")).toBeInTheDocument(),
    );
    const sent = mockApi.updateStageLimits.mock.calls[0][0];
    expect(sent.rerank).toBe(false);
    expect(sent.graph_rag).toBe(true);
    expect(Object.keys(sent)).toHaveLength(8);
  });

  it("saves null when every stage is allowed again", async () => {
    mockApi.updateStageLimits.mockResolvedValue(policy(null));
    renderEditor({ rerank: false });
    expect(screen.getByLabelText("Allow every stage")).not.toBeChecked();
    expect(screen.getByLabelText("Reranking")).not.toBeChecked();
    expect(screen.getByLabelText("Graph retrieval")).toBeChecked();
    await userEvent.click(screen.getByLabelText("Allow every stage"));
    await userEvent.click(screen.getByText("Save stage limits"));
    await waitFor(() =>
      expect(mockApi.updateStageLimits).toHaveBeenCalledWith(null),
    );
  });

  it("shows a safe error message when saving fails", async () => {
    mockApi.updateStageLimits.mockRejectedValue(
      new ApiClientError({
        status: 422,
        code: "unknown_stage",
        message: "stage_limits names an unknown stage",
        details: null,
        requestId: null,
        userMessage: "Some stage names are not supported.",
        actionMessage: "Check the stages.",
        retryable: false,
      }),
    );
    renderEditor(null);
    await userEvent.click(screen.getByText("Save stage limits"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.queryByText("Stage limits saved.")).not.toBeInTheDocument();
  });

  it("is read-only without edit rights", () => {
    renderEditor(null, false);
    expect(screen.queryByText("Save stage limits")).not.toBeInTheDocument();
    expect(screen.getByText(/Only owners and admins/)).toBeInTheDocument();
    expect(screen.getByLabelText("Allow every stage")).toBeDisabled();
  });

  it("builds the limits from a draft", () => {
    const allowed = {
      query_rewriting: true,
      rerank: false,
      conflict_detection: true,
      grounded_verification: true,
      planner_critic_refiner: true,
      tree_search: true,
      graph_rag: true,
      chat_tool_orchestration: true,
    };
    expect(stageLimitsFromDraft({ allowAll: true, allowed })).toBeNull();
    expect(stageLimitsFromDraft({ allowAll: false, allowed })).toEqual(allowed);
  });
});
