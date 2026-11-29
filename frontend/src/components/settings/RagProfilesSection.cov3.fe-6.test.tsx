import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  archiveRagProfile: vi.fn(),
  createRagProfile: vi.fn(),
  listRagProfileVersions: vi.fn(),
  listRagProfiles: vi.fn(),
  rollbackRagProfile: vi.fn(),
  setDefaultRagProfile: vi.fn(),
  unarchiveRagProfile: vi.fn(),
  updateRagProfile: vi.fn(),
}));
const auth = vi.hoisted(() => ({ role: "admin" as string | null }));

vi.mock("@/lib/api/rag-profiles", () => ({
  archiveRagProfile: (...a: unknown[]) => api.archiveRagProfile(...a),
  createRagProfile: (...a: unknown[]) => api.createRagProfile(...a),
  listRagProfileVersions: (...a: unknown[]) => api.listRagProfileVersions(...a),
  listRagProfiles: (...a: unknown[]) => api.listRagProfiles(...a),
  rollbackRagProfile: (...a: unknown[]) => api.rollbackRagProfile(...a),
  setDefaultRagProfile: (...a: unknown[]) => api.setDefaultRagProfile(...a),
  unarchiveRagProfile: (...a: unknown[]) => api.unarchiveRagProfile(...a),
  updateRagProfile: (...a: unknown[]) => api.updateRagProfile(...a),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: auth.role ? { role: auth.role } : null,
    },
  }),
}));

import { RagProfilesSection } from "@/components/settings/RagProfilesSection";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

function profile(over: Record<string, unknown> = {}) {
  return {
    profile_id: "p1",
    organization_id: "org-1",
    name: "Support answers",
    description: null,
    config: {},
    is_default: false,
    is_archived: false,
    version: 2,
    created_by_id: null,
    updated_by_id: null,
    created_at: "2026-06-01T08:00:00Z",
    updated_at: "2026-06-01T08:00:00Z",
    ...over,
  };
}

const FULL_CONFIG = {
  top_k: 25,
  rerank_enabled: true,
  rerank_provider: "local",
  rerank_model: "mini",
  rerank_timeout_seconds: 3,
  rerank_batch_size: 8,
  rerank_input_max_candidates: 30,
  rerank_max_candidate_chars: 1000,
  rerank_fallback_behavior: "disabled",
  confidence_threshold: 0.5,
  citation_strictness: "strict",
  model_provider: "openai",
  model_name: "model-a",
  prompt_template: "Answer only from context.",
  safety_mode: "strict",
  max_context_tokens: 4096,
};

function listOf(items: unknown[]) {
  return { items, total: items.length, limit: 50, offset: 0 };
}

function versionItem(versionNumber: number, changeNote: string | null) {
  return {
    version_id: `v-${versionNumber}`,
    rag_profile_id: "p1",
    version_number: versionNumber,
    config_snapshot: {},
    change_note: changeNote,
    changed_by_id: null,
    created_at: "2026-06-01T08:00:00Z",
  };
}

function serverError() {
  return normalizeApiError({ status: 500, payload: {} });
}

/** Collects unhandled rejections raised while `run` executes. */
async function captureUnhandled(run: () => Promise<void>): Promise<unknown[]> {
  const previous = process.listeners("unhandledRejection");
  process.removeAllListeners("unhandledRejection");
  const seen: unknown[] = [];
  process.on("unhandledRejection", (reason) => {
    seen.push(reason);
  });
  try {
    await run();
    await new Promise((resolve) => setTimeout(resolve, 20));
  } finally {
    process.removeAllListeners("unhandledRejection");
    for (const listener of previous) {
      process.on("unhandledRejection", listener);
    }
  }
  return seen;
}

async function card(name: string) {
  const title = await screen.findByText(name);
  return within(title.closest("article") as HTMLElement);
}

function submit(buttonName: string) {
  const button = screen.getByRole("button", { name: buttonName });
  fireEvent.submit(button.closest("form") as HTMLFormElement);
}

function type(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  auth.role = "admin";
  api.listRagProfiles.mockResolvedValue(listOf([profile()]));
  api.listRagProfileVersions.mockResolvedValue({ items: [], total: 0 });
  api.createRagProfile.mockResolvedValue(profile());
  api.updateRagProfile.mockResolvedValue(profile());
  api.archiveRagProfile.mockResolvedValue(profile());
  api.unarchiveRagProfile.mockResolvedValue(profile());
  api.setDefaultRagProfile.mockResolvedValue(profile());
  api.rollbackRagProfile.mockResolvedValue(profile());
});

describe("RagProfilesSection access and list states", () => {
  it.each(["member", null])("restricts the section for role %s", (role) => {
    auth.role = role;
    renderWithProviders(<RagProfilesSection />);
    expect(screen.getByText("RAG profiles restricted")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "New profile" }),
    ).not.toBeInTheDocument();
  });

  it("shows loading, then an error that can be retried", async () => {
    auth.role = "owner";
    api.listRagProfiles.mockRejectedValueOnce(serverError());
    renderWithProviders(<RagProfilesSection />);
    expect(screen.getByText("Loading RAG profiles…")).toBeInTheDocument();
    expect(
      await screen.findByText(getApiErrorMessage(serverError())),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Support answers")).toBeInTheDocument();
  });

  it("shows the empty state and reloads with archived profiles", async () => {
    api.listRagProfiles.mockResolvedValue(listOf([]));
    renderWithProviders(<RagProfilesSection />);
    expect(await screen.findByText("No RAG profiles yet.")).toBeInTheDocument();
    expect(api.listRagProfiles).toHaveBeenLastCalledWith({
      include_archived: false,
    });
    fireEvent.click(screen.getByLabelText("Show archived profiles"));
    await waitFor(() =>
      expect(api.listRagProfiles).toHaveBeenLastCalledWith({
        include_archived: true,
      }),
    );
  });

  it("summarises config defaults and hides actions by profile state", async () => {
    api.listRagProfiles.mockResolvedValue(
      listOf([
        profile({ name: "Plain" }),
        profile({
          profile_id: "p2",
          name: "Main",
          description: "Primary profile",
          is_default: true,
          config: FULL_CONFIG,
        }),
        profile({ profile_id: "p3", name: "Old", is_archived: true }),
      ]),
    );
    renderWithProviders(<RagProfilesSection />);

    const plain = await card("Plain");
    expect(
      plain.getByText("top_k: 10 · strictness: moderate · safety: standard"),
    ).toBeInTheDocument();
    expect(
      plain.getByRole("button", { name: "Make default" }),
    ).toBeInTheDocument();
    expect(plain.getByRole("button", { name: "Archive" })).toBeInTheDocument();

    const main = await card("Main");
    expect(main.getByText("Default")).toBeInTheDocument();
    expect(main.getByText("Primary profile")).toBeInTheDocument();
    expect(
      main.getByText(
        "top_k: 25 · strictness: strict · safety: strict · rerank on",
      ),
    ).toBeInTheDocument();
    expect(main.queryByRole("button", { name: "Make default" })).toBeNull();
    expect(main.queryByRole("button", { name: "Archive" })).toBeNull();
    expect(main.getByRole("button", { name: "Edit" })).toBeInTheDocument();

    const old = await card("Old");
    expect(old.getByText("Archived")).toBeInTheDocument();
    expect(old.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(old.queryByRole("button", { name: "Make default" })).toBeNull();
    expect(old.getByRole("button", { name: "Unarchive" })).toBeInTheDocument();
  });
});

describe("RagProfilesSection card actions", () => {
  it("makes a profile the default and confirms it", async () => {
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Make default" }));
    expect(
      await screen.findByText("Default profile updated."),
    ).toBeInTheDocument();
    expect(api.setDefaultRagProfile).toHaveBeenCalledWith("p1");
  });

  it("archives an active profile", async () => {
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Profile archived.")).toBeInTheDocument();
    expect(api.archiveRagProfile).toHaveBeenCalledWith("p1");
    expect(api.unarchiveRagProfile).not.toHaveBeenCalled();
  });

  it("unarchives an archived profile", async () => {
    api.listRagProfiles.mockResolvedValue(
      listOf([profile({ is_archived: true })]),
    );
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Unarchive" }));
    expect(await screen.findByText("Profile unarchived.")).toBeInTheDocument();
    expect(api.unarchiveRagProfile).toHaveBeenCalledWith("p1");
    expect(api.archiveRagProfile).not.toHaveBeenCalled();
  });

  it.each([
    ["Make default", "setDefaultRagProfile"],
    ["Archive", "archiveRagProfile"],
  ] as const)("shows the API error when %s fails", async (button, method) => {
    api[method].mockRejectedValue(serverError());
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    await captureUnhandled(async () => {
      fireEvent.click(item.getByRole("button", { name: button }));
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
  });

  it("does not leak a rejection when an action fails", async () => {
    api.setDefaultRagProfile.mockRejectedValue(serverError());
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    const unhandled = await captureUnhandled(async () => {
      fireEvent.click(item.getByRole("button", { name: "Make default" }));
      await screen.findByText(getApiErrorMessage(serverError()));
    });
    expect(unhandled).toEqual([]);
  });

  it("lists versions, rolls back an older one and collapses", async () => {
    api.listRagProfileVersions.mockResolvedValue({
      items: [versionItem(2, null), versionItem(1, "first cut")],
      total: 2,
    });
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Version history" }));
    expect(item.getByText("Loading version history…")).toBeInTheDocument();
    expect(
      await item.findByText("Version history — current v2"),
    ).toBeInTheDocument();
    expect(item.getByText("Current")).toBeInTheDocument();
    expect(item.getByText(/· first cut$/)).toBeInTheDocument();
    expect(item.getAllByRole("button", { name: "Rollback" })).toHaveLength(1);

    fireEvent.click(item.getByRole("button", { name: "Rollback" }));
    expect(await screen.findByText("Profile rolled back.")).toBeInTheDocument();
    expect(api.rollbackRagProfile).toHaveBeenCalledWith("p1", {
      version_number: 1,
      change_note: "Rollback to v1",
    });

    fireEvent.click(item.getByRole("button", { name: "Version history" }));
    expect(item.queryByText("Version history — current v2")).toBeNull();
  });

  it("shows the API error when a rollback fails", async () => {
    api.listRagProfileVersions.mockResolvedValue({
      items: [versionItem(1, null)],
      total: 1,
    });
    api.rollbackRagProfile.mockRejectedValue(serverError());
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Version history" }));
    const rollback = await item.findByRole("button", { name: "Rollback" });
    await captureUnhandled(async () => {
      fireEvent.click(rollback);
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
  });

  it("shows an empty history and retries a failed history load", async () => {
    api.listRagProfileVersions.mockRejectedValueOnce(serverError());
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Version history" }));
    fireEvent.click(await item.findByRole("button", { name: "Retry" }));
    expect(
      await item.findByText("No version snapshots found."),
    ).toBeInTheDocument();
    expect(api.listRagProfileVersions).toHaveBeenCalledTimes(2);
  });
});

describe("RagProfilesSection create form", () => {
  async function openCreate() {
    renderWithProviders(<RagProfilesSection />);
    fireEvent.click(screen.getByRole("button", { name: "New profile" }));
    expect(screen.getByText("New RAG Profile")).toBeInTheDocument();
  }

  it("requires a name and can be cancelled", async () => {
    await openCreate();
    submit("Create profile");
    expect(
      await screen.findByText("Profile name is required."),
    ).toBeInTheDocument();
    expect(api.createRagProfile).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("New RAG Profile")).toBeNull();
    expect(
      screen.getByRole("button", { name: "New profile" }),
    ).toBeInTheDocument();
  });

  it("creates a profile with empty optional fields sent as null", async () => {
    await openCreate();
    expect(screen.queryByLabelText("Rerank Provider")).toBeNull();
    type("Profile Name", "  Fresh  ");
    submit("Create profile");
    expect(await screen.findByText("RAG profile created.")).toBeInTheDocument();
    expect(screen.queryByText("New RAG Profile")).toBeNull();
    expect(api.createRagProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "Fresh",
        description: null,
        set_as_default: false,
        change_note: null,
        config: expect.objectContaining({
          top_k: 10,
          rerank_enabled: false,
          rerank_provider: null,
          rerank_timeout_seconds: null,
          max_context_tokens: null,
          model_name: null,
          prompt_template: null,
          citation_strictness: "moderate",
          safety_mode: "standard",
        }),
      }),
    );
  });

  it("sends reranking settings, notes and the default flag", async () => {
    await openCreate();
    type("Profile Name", "Reranked");
    type("Description", "With reranking");
    type("Change Note", "initial setup");
    type("Max Context Tokens", "2048");
    fireEvent.click(screen.getByLabelText("Set as organization default"));
    fireEvent.click(screen.getByLabelText("Enable reranking"));
    type("Rerank Provider", "local");
    type("Rerank Model", "mini");
    type("Timeout Seconds", "2.5");
    type("Batch Size", "16");
    type("Input Max Candidates", "40");
    type("Candidate Char Limit", "2000");
    type("Fallback Behavior", "disabled");
    submit("Create profile");

    await waitFor(() => expect(api.createRagProfile).toHaveBeenCalled());
    expect(api.createRagProfile.mock.calls[0][0]).toMatchObject({
      name: "Reranked",
      description: "With reranking",
      change_note: "initial setup",
      set_as_default: true,
      config: {
        rerank_enabled: true,
        rerank_provider: "local",
        rerank_model: "mini",
        rerank_timeout_seconds: 2.5,
        rerank_batch_size: 16,
        rerank_input_max_candidates: 40,
        rerank_max_candidate_chars: 2000,
        rerank_fallback_behavior: "disabled",
        max_context_tokens: 2048,
      },
    });
  });

  it("keeps the form open with the error and shows a pending label", async () => {
    let reject: (error: unknown) => void = () => undefined;
    api.createRagProfile.mockReturnValue(
      new Promise((_resolve, rej) => {
        reject = rej;
      }),
    );
    await openCreate();
    type("Profile Name", "Broken");
    await captureUnhandled(async () => {
      submit("Create profile");
      expect(
        await screen.findByRole("button", { name: "Saving…" }),
      ).toBeDisabled();
      reject(serverError());
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("New RAG Profile")).toBeInTheDocument();
  });
});

describe("RagProfilesSection edit form", () => {
  async function openEdit(over: Record<string, unknown> = {}) {
    api.listRagProfiles.mockResolvedValue(listOf([profile(over)]));
    renderWithProviders(<RagProfilesSection />);
    const item = await card("Support answers");
    fireEvent.click(item.getByRole("button", { name: "Edit" }));
    expect(screen.getByText('Edit "Support answers"')).toBeInTheDocument();
  }

  it("prefills the stored configuration and saves the changes", async () => {
    await openEdit({
      description: "Stored",
      is_default: true,
      config: FULL_CONFIG,
    });
    expect(screen.getByLabelText("Profile Name")).toHaveValue(
      "Support answers",
    );
    expect(screen.getByLabelText("Description")).toHaveValue("Stored");
    expect(screen.getByLabelText("Top-K")).toHaveValue(25);
    expect(screen.getByLabelText("Rerank Provider")).toHaveValue("local");
    expect(screen.getByLabelText("Fallback Behavior")).toHaveValue("disabled");
    expect(screen.getByLabelText("Set as organization default")).toBeChecked();

    type("Top-K", "40");
    type("Change Note", "wider");
    submit("Save changes");
    expect(await screen.findByText("RAG profile updated.")).toBeInTheDocument();
    expect(api.updateRagProfile).toHaveBeenCalledWith(
      "p1",
      expect.objectContaining({
        name: "Support answers",
        description: "Stored",
        set_as_default: true,
        change_note: "wider",
        config: expect.objectContaining({
          top_k: 40,
          rerank_batch_size: 8,
          confidence_threshold: 0.5,
          max_context_tokens: 4096,
        }),
      }),
    );
  });

  it("fills defaults for a bare profile and sends nulls", async () => {
    await openEdit();
    expect(screen.getByLabelText("Top-K")).toHaveValue(10);
    expect(screen.getByLabelText("Citation Strictness")).toHaveValue(
      "moderate",
    );
    expect(screen.getByLabelText("Safety Mode")).toHaveValue("standard");
    submit("Save changes");
    await waitFor(() => expect(api.updateRagProfile).toHaveBeenCalled());
    expect(api.updateRagProfile.mock.calls[0][1]).toMatchObject({
      description: null,
      set_as_default: false,
      change_note: null,
    });
  });

  it("shows the API error on a failed update and cancels back", async () => {
    api.updateRagProfile.mockRejectedValue(serverError());
    await openEdit();
    await captureUnhandled(async () => {
      submit("Save changes");
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText('Edit "Support answers"')).toBeNull();
    expect(screen.queryByText(getApiErrorMessage(serverError()))).toBeNull();
  });

  it("keeps the stored prompt template when editing", async () => {
    await openEdit({ config: FULL_CONFIG });
    expect(screen.getByLabelText(/Prompt Template/)).toHaveValue(
      "Answer only from context.",
    );
  });

  const HIDDEN_CONFIG = {
    chunk_filter: { language: "en" },
    hybrid_retrieval_enabled: true,
    hybrid_vector_weight: 0.4,
    query_rewriting_enabled: false,
    grounded_answer_verification_enabled: true,
    grounded_answer_verification_mode: "strict",
    stale_threshold_days: 90,
    context_packing_enabled: true,
    context_budget_max_tokens: 2000,
    planner_high_risk_strategies: ["comparison"],
    retrieval_strategy_override: "hybrid",
  };

  it("keeps every stored setting the form does not expose", async () => {
    await openEdit({ config: { ...FULL_CONFIG, ...HIDDEN_CONFIG } });
    type("Top-K", "40");
    submit("Save changes");
    await waitFor(() => expect(api.updateRagProfile).toHaveBeenCalled());
    expect(api.updateRagProfile.mock.calls[0][1].config).toEqual({
      ...FULL_CONFIG,
      ...HIDDEN_CONFIG,
      top_k: 40,
    });
  });

  it("clears the prompt template when the box is emptied", async () => {
    await openEdit({ config: { ...FULL_CONFIG, ...HIDDEN_CONFIG } });
    type(/Prompt Template/, "");
    submit("Save changes");
    await waitFor(() => expect(api.updateRagProfile).toHaveBeenCalled());
    expect(api.updateRagProfile.mock.calls[0][1].config).toMatchObject({
      prompt_template: null,
      hybrid_retrieval_enabled: true,
    });
  });
});
